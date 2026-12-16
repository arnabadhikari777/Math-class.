// Protocol v2 for the C++ answer-verification engine (JSON Lines over stdin/stdout).
// The engine never speaks first and never works on its own: every action answers a request line sent by the Go
// orchestrator. It cannot contact another engine. Phase 2 adds answer.verify (see verify.hpp).
#pragma once

#include <chrono>
#include <string>
#include <utility>

#include "json_min.hpp"
#include "verify.hpp"

namespace hqm {

constexpr const char* kName = "answer-verification-cpp";
constexpr const char* kVersion = "0.2.0";
constexpr const char* kLanguage = "cpp";

inline std::chrono::steady_clock::time_point& started_at() {
    static std::chrono::steady_clock::time_point t = std::chrono::steady_clock::now();
    return t;
}

namespace detail {

inline bool valid_id(const std::string& s) {
    if (s.size() < 8 || s.size() > 64) return false;
    for (unsigned char c : s) if (!(std::isalnum(c) || c == '.' || c == '_' || c == '-')) return false;
    return true;
}

inline bool valid_operation(const std::string& s) {
    if (s.size() > 80) return false;
    int parts = 0;
    size_t i = 0;
    while (i <= s.size()) {
        size_t j = s.find('.', i);
        if (j == std::string::npos) j = s.size();
        if (j == i || !(s[i] >= 'a' && s[i] <= 'z')) return false;
        for (size_t k = i; k < j; ++k) {
            char c = s[k];
            if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_')) return false;
        }
        ++parts;
        i = j + 1;
    }
    return parts >= 2;
}

struct Err {
    const char* code;
    const char* message;
};

inline std::string response(const std::string* rid, const std::string& data, const Err* e) {
    std::string o = "{\"protocol_version\":\"2\",\"request_id\":";
    o += rid ? json_escape(*rid) : "null";
    o += std::string(",\"engine\":{\"name\":\"") + kName + "\",\"version\":\"" + kVersion + "\",\"language\":\"" + kLanguage + "\"}";
    if (!e) {
        o += ",\"ok\":true,\"status\":\"succeeded\",\"data\":" + data + ",\"error\":null}";
    } else {
        o += ",\"ok\":false,\"status\":\"failed\",\"data\":null,\"error\":{\"code\":" + json_escape(e->code) +
             ",\"message\":" + json_escape(e->message) + ",\"retryable\":false}}";
    }
    return o;
}

}  // namespace detail

// Handles one request line. Returns {response line, keep running}.
inline std::pair<std::string, bool> handle_line(const std::string& line) {
    using detail::Err;
    Value req;
    if (!parse_json(line, req)) {
        Err e{"invalid_json", "Request line is not valid JSON"};
        return {detail::response(nullptr, "", &e), true};
    }
    if (req.type != Value::Type::Object) {
        Err e{"invalid_request", "Request must be a JSON object"};
        return {detail::response(nullptr, "", &e), true};
    }
    std::string rid_s;
    const std::string* rid = nullptr;
    auto it = req.obj.find("request_id");
    if (it != req.obj.end() && it->second.type == Value::Type::String && detail::valid_id(it->second.str)) {
        rid_s = it->second.str;
        rid = &rid_s;
    }
    auto fail = [&](const char* code, const char* msg) {
        Err e{code, msg};
        return std::make_pair(detail::response(rid, "", &e), true);
    };
    auto pv = req.obj.find("protocol_version");
    if (pv == req.obj.end() || pv->second.type != Value::Type::String) return fail("invalid_request", "protocol_version is required");
    if (pv->second.str != "2") return fail("unsupported_protocol", "Only protocol_version 2 is supported");
    for (const auto& kv : req.obj) {
        const std::string& k = kv.first;
        if (k != "protocol_version" && k != "request_id" && k != "task_id" && k != "operation" && k != "params" && k != "deadline_ms")
            return fail("invalid_request", "Unknown field in request");
    }
    for (const char* k : {"request_id", "task_id"}) {
        auto f = req.obj.find(k);
        if (f == req.obj.end() || f->second.type != Value::Type::String || !detail::valid_id(f->second.str))
            return fail("invalid_request", "request_id/task_id is missing or invalid");
    }
    auto opi = req.obj.find("operation");
    if (opi == req.obj.end() || opi->second.type != Value::Type::String || !detail::valid_operation(opi->second.str))
        return fail("invalid_request", "operation is missing or invalid");
    auto pi = req.obj.find("params");
    if (pi != req.obj.end() && pi->second.type != Value::Type::Object) return fail("invalid_request", "params must be an object");
    auto di = req.obj.find("deadline_ms");
    if (di != req.obj.end()) {
        const Value& d = di->second;
        bool okint = d.type == Value::Type::Number && !d.str.empty() && d.str.size() <= 7;
        if (okint) for (char c : d.str) if (c < '0' || c > '9') okint = false;
        if (okint) { long n = std::stol(d.str); okint = n >= 1 && n <= 600000; }
        if (!okint) return fail("invalid_request", "deadline_ms must be an integer between 1 and 600000");
    }

    const std::string& op = opi->second.str;
    if (op == "system.ping") return {detail::response(rid, "{\"pong\":true}", nullptr), true};
    if (op == "system.health") {
        long up = (long)std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - started_at()).count();
        std::string d = "{\"state\":\"ready\",\"uptime_ms\":" + std::to_string(up) +
                        ",\"phase\":2,\"details\":{\"role\":\"independent answer verification (long double, precedence climbing)\",\"algorithms_implemented\":3}}";
        return {detail::response(rid, d, nullptr), true};
    }
    if (op == "system.describe") {
        std::string d = std::string("{\"name\":\"") + kName + "\",\"version\":\"" + kVersion + "\",\"language\":\"" + kLanguage +
                        "\",\"kind\":\"verification\",\"phase\":2,\"operations\":[\"system.ping\",\"system.health\",\"system.describe\",\"system.shutdown\",\"answer.verify\"],"
                        "\"notes\":\"Phase 2: deterministic verification of calculations and equations; everything else is reported as not_checkable.\"}";
        return {detail::response(rid, d, nullptr), true};
    }
    if (op == "system.shutdown") return {detail::response(rid, "{\"stopping\":true}", nullptr), false};
    if (op == "answer.verify") {
        std::string data, why;
        Value empty;
        if (!verify::verify(pi != req.obj.end() ? pi->second : empty, data, why)) {
            Err e{"invalid_request", why.c_str()};
            return {detail::response(rid, "", &e), true};
        }
        return {detail::response(rid, data, nullptr), true};
    }
    return fail("unsupported_operation", "Operation is not supported by this engine");
}

}  // namespace hqm
