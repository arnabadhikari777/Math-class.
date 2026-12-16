// Minimal JSON value + parser (validation and field access only). Header-only, C++17, standard library only.
// Reused unchanged from the previous C++ engines' protocol header (the parser itself is protocol-independent).
#pragma once

#include <cctype>
#include <cstdint>
#include <cstdio>
#include <map>
#include <string>
#include <vector>

namespace hqm {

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

// Length of the valid UTF-8 sequence that starts at s[i] (1-4), or 0 when the bytes there are not valid UTF-8
// (stray continuation byte, truncated sequence, overlong form, surrogate, or above U+10FFFF).
inline size_t utf8_seq_len(const std::string& s, size_t i) {
    const unsigned char c = (unsigned char)s[i];
    if (c < 0x80) return 1;
    size_t n; unsigned cp;
    if (c >= 0xC2 && c <= 0xDF) { n = 2; cp = c & 0x1F; }
    else if (c >= 0xE0 && c <= 0xEF) { n = 3; cp = c & 0x0F; }
    else if (c >= 0xF0 && c <= 0xF4) { n = 4; cp = c & 0x07; }
    else return 0;
    if (i + n > s.size()) return 0;
    for (size_t k = 1; k < n; ++k) {
        const unsigned char cc = (unsigned char)s[i + k];
        if ((cc & 0xC0) != 0x80) return 0;
        cp = (cp << 6) | (cc & 0x3F);
    }
    if ((n == 3 && cp < 0x800) || (n == 4 && cp < 0x10000) || cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)) return 0;
    return n;
}

// The whole character that starts at s[i] - never half of a multi-byte character - or U+FFFD when the bytes are malformed.
inline std::string utf8_char_at(const std::string& s, size_t i) {
    const size_t n = utf8_seq_len(s, i);
    return n ? s.substr(i, n) : std::string("\xEF\xBF\xBD");
}

// A JSON string literal that is ALWAYS valid UTF-8 (RFC 8259): well-formed sequences are copied, every malformed byte becomes U+FFFD.
// Without this a reply could contain half of a multi-byte character (for example "\u20B9" cut after its first byte) and no JSON
// parser would accept it.
inline std::string json_escape(const std::string& s) {
    std::string o = "\"";
    for (size_t i = 0; i < s.size();) {
        const unsigned char c = (unsigned char)s[i];
        if (c >= 0x80) {
            const size_t n = utf8_seq_len(s, i);
            if (n == 0) { o += "\xEF\xBF\xBD"; ++i; }
            else { o.append(s, i, n); i += n; }
            continue;
        }
        switch (c) {
            case '"': o += "\\\""; break; case '\\': o += "\\\\"; break;
            case '\n': o += "\\n"; break; case '\r': o += "\\r"; break; case '\t': o += "\\t"; break;
            default:
                if (c < 0x20) { char b[8]; std::snprintf(b, sizeof b, "\\u%04x", c); o += b; }
                else o += char(c);
        }
        ++i;
    }
    return o + "\"";
}

}  // namespace hqm
