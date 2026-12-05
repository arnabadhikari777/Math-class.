// Engine stdin/stdout protocol for C++ engines (contract: shared/contracts/engine-*.schema.json).
// One JSON object per line in -> exactly one JSON object per line out. Logs go to stderr.
// Header-only, C++17, standard library only. This shim is intentionally duplicated per engine;
// shared/conformance guards against drift.
#pragma once

#include <algorithm>
#include <cctype>
#include <exception>
#include <functional>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <ctime>
#include <iostream>
#include <map>
#include <string>
#include <vector>

namespace hqm {

constexpr const char* kProtocolVersion = "1";

// ---- minimal JSON value + parser (validation and field access only) --------------------------
struct Value {
    enum class Type { Null, Bool, Number, String, Array, Object } type = Type::Null;
    std::string str;                                  // String / raw Number text
    std::vector<Value> arr;
    std::map<std::string, Value> obj;
};

class Parser {
public:
    explicit Parser(const std::string& s) : s_(s) {}
    bool parse(Value& out) {
        skip();
        if (!value(out, 0)) return false;
        skip();
        return pos_ == s_.size();
    }
private:
    const std::string& s_;
    size_t pos_ = 0;
    void skip() { while (pos_ < s_.size() && (s_[pos_] == ' ' || s_[pos_] == '\t' || s_[pos_] == '\n' || s_[pos_] == '\r')) ++pos_; }
    bool lit(const char* w) {
        size_t n = std::char_traits<char>::length(w);
        if (s_.compare(pos_, n, w) != 0) return false;
        pos_ += n; return true;
    }
    static void utf8(std::string& o, uint32_t c) {
        if (c < 0x80) o += char(c);
        else if (c < 0x800) { o += char(0xC0 | (c >> 6)); o += char(0x80 | (c & 0x3F)); }
        else if (c < 0x10000) { o += char(0xE0 | (c >> 12)); o += char(0x80 | ((c >> 6) & 0x3F)); o += char(0x80 | (c & 0x3F)); }
        else { o += char(0xF0 | (c >> 18)); o += char(0x80 | ((c >> 12) & 0x3F)); o += char(0x80 | ((c >> 6) & 0x3F)); o += char(0x80 | (c & 0x3F)); }
    }
    bool hex4(uint32_t& v) {
        if (pos_ + 4 > s_.size()) return false;
        v = 0;
        for (int i = 0; i < 4; ++i) {
            char c = s_[pos_++]; v <<= 4;
            if (c >= '0' && c <= '9') v |= uint32_t(c - '0');
            else if (c >= 'a' && c <= 'f') v |= uint32_t(c - 'a' + 10);
            else if (c >= 'A' && c <= 'F') v |= uint32_t(c - 'A' + 10);
            else return false;
        }
        return true;
    }
    bool string(std::string& out) {
        if (pos_ >= s_.size() || s_[pos_] != '"') return false;
        ++pos_;
        while (pos_ < s_.size()) {
            unsigned char c = static_cast<unsigned char>(s_[pos_++]);
            if (c == '"') return true;
            if (c < 0x20) return false;
            if (c != '\\') { out += char(c); continue; }
            if (pos_ >= s_.size()) return false;
            char e = s_[pos_++];
            switch (e) {
                case '"': out += '"'; break; case '\\': out += '\\'; break; case '/': out += '/'; break;
                case 'b': out += '\b'; break; case 'f': out += '\f'; break; case 'n': out += '\n'; break;
                case 'r': out += '\r'; break; case 't': out += '\t'; break;
                case 'u': {
                    uint32_t cp;
                    if (!hex4(cp)) return false;
                    if (cp >= 0xD800 && cp <= 0xDBFF) {
                        uint32_t lo;
                        if (s_.compare(pos_, 2, "\\u") != 0) return false;
                        pos_ += 2;
                        if (!hex4(lo) || lo < 0xDC00 || lo > 0xDFFF) return false;
                        cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                    } else if (cp >= 0xDC00 && cp <= 0xDFFF) return false;
                    utf8(out, cp); break;
                }
                default: return false;
            }
        }
        return false;
    }
    bool digit() const { return pos_ < s_.size() && std::isdigit(static_cast<unsigned char>(s_[pos_])); }
    bool number(Value& v) {
        size_t start = pos_;
        if (pos_ < s_.size() && s_[pos_] == '-') ++pos_;
        if (!digit()) return false;
        if (s_[pos_] == '0') ++pos_; else while (digit()) ++pos_;
        if (pos_ < s_.size() && s_[pos_] == '.') {
            ++pos_;
            if (!digit()) return false;
            while (digit()) ++pos_;
        }
        if (pos_ < s_.size() && (s_[pos_] == 'e' || s_[pos_] == 'E')) {
            ++pos_;
            if (pos_ < s_.size() && (s_[pos_] == '+' || s_[pos_] == '-')) ++pos_;
            if (!digit()) return false;
            while (digit()) ++pos_;
        }
        v.type = Value::Type::Number; v.str = s_.substr(start, pos_ - start);
        return true;
    }
    bool value(Value& v, int depth) {
        if (depth > 64 || pos_ >= s_.size()) return false;
        char c = s_[pos_];
        if (c == '{') {
            ++pos_; v.type = Value::Type::Object; skip();
            if (pos_ < s_.size() && s_[pos_] == '}') { ++pos_; return true; }
            for (;;) {
                skip(); std::string key;
                if (!string(key)) return false;
                skip();
                if (pos_ >= s_.size() || s_[pos_++] != ':') return false;
                skip();
                Value child;
                if (!value(child, depth + 1)) return false;
                v.obj[key] = std::move(child);
                skip();
                if (pos_ >= s_.size()) return false;
                if (s_[pos_] == ',') { ++pos_; continue; }
                if (s_[pos_] == '}') { ++pos_; return true; }
                return false;
            }
        }
        if (c == '[') {
            ++pos_; v.type = Value::Type::Array; skip();
            if (pos_ < s_.size() && s_[pos_] == ']') { ++pos_; return true; }
            for (;;) {
                skip(); Value child;
                if (!value(child, depth + 1)) return false;
                v.arr.push_back(std::move(child));
                skip();
                if (pos_ >= s_.size()) return false;
                if (s_[pos_] == ',') { ++pos_; continue; }
                if (s_[pos_] == ']') { ++pos_; return true; }
                return false;
            }
        }
        if (c == '"') { v.type = Value::Type::String; return string(v.str); }
        if (c == 't') { v.type = Value::Type::Bool; v.str = "true"; return lit("true"); }
        if (c == 'f') { v.type = Value::Type::Bool; v.str = "false"; return lit("false"); }
        if (c == 'n') { v.type = Value::Type::Null; return lit("null"); }
        return number(v);
    }
};

inline bool parse_json(const std::string& text, Value& out) { return Parser(text).parse(out); }

// ---- output helpers --------------------------------------------------------------------------
inline std::string json_escape(const std::string& s) {
    std::string o = "\"";
    for (unsigned char c : s) {
        switch (c) {
            case '"': o += "\\\""; break; case '\\': o += "\\\\"; break;
            case '\n': o += "\\n"; break; case '\r': o += "\\r"; break; case '\t': o += "\\t"; break;
            default:
                if (c < 0x20) { char b[8]; std::snprintf(b, sizeof b, "\\u%04x", c); o += b; }
                else o += char(c);
        }
    }
    return o + "\"";
}

inline bool valid_id(const std::string& s) {
    if (s.size() < 8 || s.size() > 64) return false;
    for (unsigned char c : s) if (!(std::isalnum(c) || c == '.' || c == '_' || c == '-')) return false;
    return true;
}
inline bool valid_operation(const std::string& s) {
    if (s.size() < 2 || s.size() > 64 || !(s[0] >= 'a' && s[0] <= 'z')) return false;
    for (unsigned char c : s) if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_')) return false;
    return true;
}

// describe lists operations sorted so every engine (any language) reports them identically.
inline std::vector<std::string> sorted_copy(std::vector<std::string> v) { std::sort(v.begin(), v.end()); return v; }

// Result of an operation handler (additive to protocol v1: handlers may add output_refs and warnings).
struct Result {
    std::string data = "null";                 // JSON text of the `data` field
    std::vector<std::string> output_refs;      // JSON text of each ref object
    std::vector<std::string> warnings;
};
// Throw from a handler to return a clean contract-shaped failure.
struct EngineError : std::exception {
    std::string code, message, details;       // details: JSON object text or empty
    bool retryable;
    EngineError(std::string c, std::string m, bool r = false, std::string d = "")
        : code(std::move(c)), message(std::move(m)), details(std::move(d)), retryable(r) {}
    const char* what() const noexcept override { return message.c_str(); }
};
using Handler = std::function<Result(const Value& request)>;

struct EngineInfo {
    std::string name, version;
    std::vector<std::string> operations;  // implemented now (listed by describe)
    std::vector<std::string> planned;     // not callable yet
    std::map<std::string, Handler> handlers;  // operations beyond describe/ping
};

// ---- request field access helpers ---------------------------------------------------------------
inline const Value* member(const Value& v, const std::string& key) {
    if (v.type != Value::Type::Object) return nullptr;
    auto it = v.obj.find(key);
    return it == v.obj.end() ? nullptr : &it->second;
}
inline const Value* params_of(const Value& req) {
    const Value* in = member(req, "input");
    return in ? member(*in, "params") : nullptr;
}
inline std::string param_str(const Value& req, const std::string& k, const std::string& def = "") {
    const Value* p = params_of(req); const Value* v = p ? member(*p, k) : nullptr;
    return (v && v->type == Value::Type::String) ? v->str : def;
}
inline double param_num(const Value& req, const std::string& k, double def) {
    const Value* p = params_of(req); const Value* v = p ? member(*p, k) : nullptr;
    return (v && v->type == Value::Type::Number) ? std::stod(v->str) : def;
}
inline bool param_bool(const Value& req, const std::string& k, bool def) {
    const Value* p = params_of(req); const Value* v = p ? member(*p, k) : nullptr;
    return (v && v->type == Value::Type::Bool) ? v->str == "true" : def;
}
inline std::string first_file_ref_path(const Value& req) {
    const Value* in = member(req, "input"); const Value* refs = in ? member(*in, "refs") : nullptr;
    if (refs && refs->type == Value::Type::Array)
        for (const auto& r : refs->arr) {
            const Value* k = member(r, "kind"); const Value* p = member(r, "path");
            if (k && k->str == "file" && p && p->type == Value::Type::String) return p->str;
        }
    return "";
}

inline std::string json_array(const std::vector<std::string>& v) {
    std::string o = "[";
    for (size_t i = 0; i < v.size(); ++i) o += (i ? "," : "") + json_escape(v[i]);
    return o + "]";
}
inline bool contains(const std::vector<std::string>& v, const std::string& x) {
    for (const auto& i : v) if (i == x) return true;
    return false;
}
inline std::string describe_json(const EngineInfo& e) {
    return "{\"name\":" + json_escape(e.name) + ",\"version\":" + json_escape(e.version) +
           ",\"protocol_version\":\"1\",\"operations\":" + json_array(sorted_copy(e.operations)) +
           ",\"planned_operations\":" + json_array(e.planned) + "}";
}

inline std::string handle_line(const EngineInfo& info, const std::string& line_in) {
    auto t0 = std::chrono::steady_clock::now();
    std::time_t now = std::time(nullptr);
    char ts[40];
    std::strftime(ts, sizeof ts, "%Y-%m-%dT%H:%M:%S+00:00", std::gmtime(&now));

    std::string line = line_in;
    while (!line.empty() && (line.back() == '\r' || line.back() == '\n')) line.pop_back();

    Value req; std::string request_id = "null", job_id = "null", operation = "null";
    std::string data, code, message, details;
    std::vector<std::string> refs, warnings;
    bool retryable = false;
    auto str_field = [&](const char* k) -> const std::string* {
        auto it = req.obj.find(k);
        return (it != req.obj.end() && it->second.type == Value::Type::String) ? &it->second.str : nullptr;
    };

    if (!parse_json(line, req)) { code = "invalid_json"; message = "Request is not valid JSON"; }
    else if (req.type != Value::Type::Object) { code = "invalid_request"; message = "Request must be a JSON object"; }
    else {
        if (auto s = str_field("request_id")) request_id = json_escape(*s);
        if (auto s = str_field("job_id")) job_id = json_escape(*s);
        if (auto s = str_field("operation")) operation = json_escape(*s);
        auto pv = str_field("protocol_version");
        if (!pv || *pv != kProtocolVersion) { code = "unsupported_protocol"; message = "Only protocol_version \"1\" is supported"; }
        else if (!str_field("request_id") || !valid_id(*str_field("request_id"))) { code = "invalid_request"; message = "Missing or invalid field: request_id"; }
        else if (!str_field("job_id") || !valid_id(*str_field("job_id"))) { code = "invalid_request"; message = "Missing or invalid field: job_id"; }
        else if (!str_field("operation") || !valid_operation(*str_field("operation"))) { code = "invalid_request"; message = "Missing or invalid field: operation"; }
        else {
            const std::string& op = *str_field("operation");
            if (op == "describe") data = describe_json(info);
            else if (op == "ping") data = "{\"pong\":true}";
            else if (auto h = info.handlers.find(op); h != info.handlers.end()) {
                try {
                    Result r = h->second(req);
                    data = r.data; refs = r.output_refs; warnings = r.warnings;
                } catch (const EngineError& e) {
                    code = e.code; message = e.message; details = e.details; retryable = e.retryable;
                } catch (const std::exception& e) {
                    std::fprintf(stderr, "{\"level\":\"ERROR\",\"engine\":\"%s\"}\n", info.name.c_str());
                    code = "internal_error"; message = "Engine failed unexpectedly"; retryable = true;
                }
            } else {
                code = contains(info.planned, op) ? "not_implemented" : "unknown_operation";
                message = "Operation '" + op + "' is not available in this engine version";
            }
        }
    }

    double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
    char dur[32]; std::snprintf(dur, sizeof dur, "%.3f", ms);
    bool ok = code.empty();
    std::string out = "{\"protocol_version\":\"1\",\"request_id\":" + request_id + ",\"job_id\":" + job_id +
        ",\"engine\":{\"name\":" + json_escape(info.name) + ",\"version\":" + json_escape(info.version) + "}" +
        ",\"operation\":" + operation + ",\"status\":" + (ok ? "\"succeeded\"" : "\"failed\"") +
        ",\"ok\":" + (ok ? "true" : "false");
    if (ok) {
        out += ",\"data\":" + data;
        if (!refs.empty()) { out += ",\"output_refs\":["; for (size_t i = 0; i < refs.size(); ++i) out += (i ? "," : "") + refs[i]; out += "]"; }
    } else {
        out += ",\"error\":{\"code\":" + json_escape(code) + ",\"message\":" + json_escape(message) +
               ",\"retryable\":" + (retryable ? "true" : "false") + (details.empty() ? "" : ",\"details\":" + details) + "}";
    }
    out += ",\"metadata\":{\"started_at\":" + json_escape(ts) + ",\"duration_ms\":" + dur + ",\"warnings\":" + json_array(warnings) + "}}";
    return out;
}

inline int serve(const EngineInfo& info, std::istream& in, std::ostream& out) {
    std::string line;
    while (std::getline(in, line)) {
        bool blank = true;
        for (char c : line) if (!(c == ' ' || c == '\t' || c == '\r')) { blank = false; break; }
        if (blank) continue;
        out << handle_line(info, line) << '\n';
        out.flush();
    }
    return 0;
}

}  // namespace hqm
