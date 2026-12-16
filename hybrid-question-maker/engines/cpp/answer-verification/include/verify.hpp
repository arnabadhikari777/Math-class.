// Deterministic answer verification (operation answer.verify) - the C++ half.
//
// An INDEPENDENT implementation of the grammar documented in shared/contracts/schemas/verification-check.schema.json and
// docs/PHASE2_ARCHITECTURE.md: long double arithmetic and a precedence-climbing parser (the Rust engine uses f64 and recursive
// descent). Both engines are held to shared/contracts/verification-vectors.json. The engine never trusts the AI's choice of
// option; whatever it cannot establish with these deterministic methods is answered "not_checkable".
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

#include "json_min.hpp"

namespace hqm {
namespace verify {

using num = long double;
constexpr num kMaxAbs = 1e15L;
constexpr num kAbsTol = 1e-9L;   // two values are "equal" when they differ by at most this (small numbers) ...
constexpr num kRelTol = 1e-13L;  // ... or by this fraction of their size (large numbers)
static const char* const kLetters[4] = {"A", "B", "C", "D"};

struct Fail {  // an evaluation / syntax problem
    std::string why;
};

inline void replace_all(std::string& s, const std::string& from, const std::string& to) {
    size_t p = 0;
    while ((p = s.find(from, p)) != std::string::npos) { s.replace(p, from.size(), to); p += to.size(); }
}
inline std::string trim(const std::string& s) {
    size_t a = s.find_first_not_of(" \t\r\n"), b = s.find_last_not_of(" \t\r\n");
    return a == std::string::npos ? "" : s.substr(a, b - a + 1);
}
inline bool is_digit(char c) { return c >= '0' && c <= '9'; }
inline bool is_alpha(char c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z'); }
inline std::string lower(std::string s) { for (auto& c : s) if (c >= 'A' && c <= 'Z') c = char(c - 'A' + 'a'); return s; }

// Unicode operators -> ASCII; a letter x / X between two numbers (with a space on at least one side) is multiplication.
inline std::string normalize(const std::string& in) {
    std::string t = in;
    replace_all(t, "\xC3\x97", "*"); replace_all(t, "\xE2\x8B\x85", "*"); replace_all(t, "\xC2\xB7", "*");
    replace_all(t, "\xC3\xB7", "/");
    replace_all(t, "\xE2\x88\x92", "-"); replace_all(t, "\xE2\x80\x93", "-"); replace_all(t, "\xE2\x80\x94", "-");
    replace_all(t, "\xC2\xB2", "^2"); replace_all(t, "\xC2\xB3", "^3"); replace_all(t, "\xC2\xA0", " ");
    std::string out;
    for (size_t i = 0; i < t.size(); ++i) {
        if ((t[i] == 'x' || t[i] == 'X') && i > 0 && i + 1 < t.size()) {
            size_t a = i; while (a > 0 && t[a - 1] == ' ') --a;
            size_t b = i + 1; while (b < t.size() && t[b] == ' ') ++b;
            if (a > 0 && b < t.size() && (is_digit(t[a - 1]) || t[a - 1] == ')') && (is_digit(t[b]) || t[b] == '(') && (a < i || b > i + 1)) {
                out += '*'; continue;
            }
        }
        out += t[i];
    }
    return out;
}

enum class T { Num, Op, LP, RP, Id };
struct Tok { T t; num v = 0; char op = 0; std::string id; };

inline std::vector<Tok> tokenize(const std::string& s) {
    std::vector<Tok> out;
    size_t i = 0;
    while (i < s.size()) {
        char c = s[i];
        if (c == ' ' || c == '\t') { ++i; continue; }
        if (is_digit(c)) {
            size_t st = i;
            while (i < s.size() && is_digit(s[i])) ++i;
            if (i < s.size() && s[i] == '.') {
                ++i;
                if (i >= s.size() || !is_digit(s[i])) throw Fail{"malformed number"};
                while (i < s.size() && is_digit(s[i])) ++i;
            }
            Tok k; k.t = T::Num; k.v = std::strtold(s.substr(st, i - st).c_str(), nullptr);
            out.push_back(k);
            if (i < s.size() && (is_alpha(s[i]) || s[i] == '.')) throw Fail{"implicit multiplication is not supported (write 2*x)"};
            continue;
        }
        if (std::string("+-*/^").find(c) != std::string::npos) { Tok k; k.t = T::Op; k.op = c; out.push_back(k); ++i; continue; }
        if (c == '(') { Tok k; k.t = T::LP; out.push_back(k); ++i; continue; }
        if (c == ')') { Tok k; k.t = T::RP; out.push_back(k); ++i; continue; }
        if (is_alpha(c)) {
            size_t st = i;
            while (i < s.size() && is_alpha(s[i])) ++i;
            Tok k; k.t = T::Id; k.id = lower(s.substr(st, i - st)); out.push_back(k);
            continue;
        }
        throw Fail{std::string("unsupported character '") + utf8_char_at(s, i) + "'"};   // the WHOLE character (not its first byte)
    }
    return out;
}

inline num guard(num v) {
    if (!std::isfinite(v)) throw Fail{"the value is not a finite number"};
    if (std::fabs(v) > kMaxAbs) throw Fail{"the number is too large"};
    return v;
}

class Eval {
public:
    Eval(std::vector<Tok> t, bool has_var, std::string var, num val) : t_(std::move(t)), has_var_(has_var), var_(std::move(var)), val_(val) {}
    num run() {
        if (t_.empty()) throw Fail{"empty expression"};
        num v = expr(0);
        if (p_ != t_.size()) throw Fail{"unexpected text after the expression"};
        return guard(v);
    }
    size_t operators() const { return ops_; }
    bool used_var() const { return used_; }
private:
    std::vector<Tok> t_;
    size_t p_ = 0, ops_ = 0;
    int depth_ = 0;
    bool has_var_, used_ = false;
    std::string var_;
    num val_;

    static int prec(char o) { return (o == '+' || o == '-') ? 1 : (o == '*' || o == '/') ? 2 : 0; }
    struct Depth { int& d; explicit Depth(int& x) : d(x) { if (++d > 100) { --d; throw Fail{"the expression is nested too deeply"}; } } ~Depth() { --d; } };

    // precedence climbing over the left-associative operators + - * /
    num expr(int min_prec) {
        Depth g(depth_);
        num lhs = unary();
        while (p_ < t_.size() && t_[p_].t == T::Op && prec(t_[p_].op) >= std::max(min_prec, 1)) {
            char o = t_[p_].op;
            int pr = prec(o);
            ++p_; ++ops_;
            num rhs = expr(pr + 1);
            if (o == '/') { if (rhs == 0) throw Fail{"division by zero"}; lhs = guard(lhs / rhs); }
            else if (o == '*') lhs = guard(lhs * rhs);
            else if (o == '+') lhs = guard(lhs + rhs);
            else lhs = guard(lhs - rhs);
        }
        return lhs;
    }
    num unary() {
        Depth g(depth_);
        if (p_ < t_.size() && t_[p_].t == T::Op && t_[p_].op == '-') { ++p_; ++ops_; return -unary(); }
        if (p_ < t_.size() && t_[p_].t == T::Op && t_[p_].op == '+') { ++p_; return unary(); }
        num base = atom();
        if (p_ < t_.size() && t_[p_].t == T::Op && t_[p_].op == '^') {
            ++p_; ++ops_;
            num e = unary();  // right associative; 2^-1 is allowed; -2^2 = -(2^2)
            return guard(std::pow(base, e));
        }
        return base;
    }
    num atom() {
        if (p_ >= t_.size()) throw Fail{"unexpected end or symbol"};
        Tok k = t_[p_];
        if (k.t == T::Num) { ++p_; return k.v; }
        if (k.t == T::LP) {
            ++p_;
            num v = expr(0);
            if (p_ >= t_.size() || t_[p_].t != T::RP) throw Fail{"missing )"};
            ++p_;
            return v;
        }
        if (k.t == T::Id) {
            ++p_;
            if (k.id == "pi") return 3.14159265358979323846264338327950288L;
            if (k.id == "sqrt" || k.id == "abs") {
                if (p_ >= t_.size() || t_[p_].t != T::LP) throw Fail{k.id + " needs ( )"};
                ++p_;
                num v = expr(0);
                if (p_ >= t_.size() || t_[p_].t != T::RP) throw Fail{"missing )"};
                ++p_; ++ops_;
                if (k.id == "abs") return std::fabs(v);
                if (v < 0) throw Fail{"square root of a negative number"};
                return guard(std::sqrt(v));
            }
            if (has_var_ && k.id == var_) { used_ = true; return val_; }
            throw Fail{"unknown name '" + k.id + "'"};
        }
        throw Fail{"unexpected end or symbol"};
    }
};

struct Value1 { num v; size_t ops; bool used; };

inline Value1 evaluate(const std::string& src, bool has_var = false, const std::string& var = "", num val = 0) {
    Eval e(tokenize(normalize(src)), has_var, var, val);
    num v = e.run();
    return {v, e.operators(), e.used_var()};
}

inline bool close(num a, num b) { return std::fabs(a - b) <= std::max<num>(kAbsTol, kRelTol * std::max(std::fabs(a), std::fabs(b))); }

// Display form of a result: an integer when the value is one (within the tolerance), otherwise 12 significant digits, no exponent,
// trailing zeros removed (the Rust engine formats identically; 12 digits are stable across f64 and long double).
inline std::string fmt_num(num v) {
    num a = std::fabs(v);
    if (std::fabs(v - std::roundl(v)) <= std::max<num>(kAbsTol, kRelTol * a)) return std::to_string((long long)std::llroundl(v));
    int decimals = a >= 1e-4L ? std::max(0, 11 - (int)std::floor(std::log10(a))) : 10;
    char b[128];
    std::snprintf(b, sizeof b, "%.*Lf", decimals, v);
    std::string s = b;
    if (s.find('.') != std::string::npos) {
        while (!s.empty() && s.back() == '0') s.pop_back();
        if (!s.empty() && s.back() == '.') s.pop_back();
    }
    return s == "-0" ? "0" : s;
}

// "36 cm" -> (36, "cm"); "\u20b930" -> (30, ""); "3/4" -> (0.75, "")
inline bool option_value(const std::string& text, num& v, std::string& unit, std::string& why) {
    std::string s = normalize(trim(text));
    for (const char* p : {"\xE2\x82\xB9", "$"}) {
        std::string pre = p;
        if (s.compare(0, pre.size(), pre) == 0) s = trim(s.substr(pre.size()));
    }
    size_t end = 0;
    for (size_t i = 0; i < s.size(); ++i) if (is_digit(s[i]) || s[i] == '.' || s[i] == ')') end = i + 1;
    std::string expr = end == 0 ? s : s.substr(0, end);
    unit = end == 0 ? "" : trim(s.substr(end));
    try {
        Value1 r = evaluate(expr);
        if (r.used) { why = "not a plain number"; return false; }
        v = r.v;
    } catch (const Fail& f) { why = "not a plain number (" + f.why + ")"; return false; }
    for (char c : unit) if (is_digit(c) || std::string("+-*/^()=").find(c) != std::string::npos) { why = "not a plain number"; return false; }
    return true;
}

static const char* const kLeads[9] = {"what is the value of", "find the value of", "how much is", "what is", "evaluate", "calculate", "simplify", "compute", "find"};

// Some(ops) when s is a syntactically valid constant expression (evaluation errors do not matter here).
inline bool syntax_ok(const std::string& s, size_t& ops) {
    std::vector<Tok> toks;
    try { toks = tokenize(normalize(s)); } catch (const Fail&) { return false; }
    if (toks.empty()) return false;
    for (const Tok& k : toks) if (k.t == T::Id && k.id != "pi" && k.id != "sqrt" && k.id != "abs") return false;
    Eval e(toks, false, "", 0);
    try { e.run(); ops = e.operators(); return true; }
    catch (const Fail& f) {
        if (f.why == "division by zero" || f.why == "the expression is nested too deeply" || f.why == "the number is too large" ||
            f.why == "the value is not a finite number" || f.why == "square root of a negative number") { ops = 1; return true; }
        return false;
    }
}

// The arithmetic written in a question that is only a calculation ("What is 12 x 7?" -> "12 * 7"); "" when it is not.
inline std::string text_expression(const std::string& question) {
    std::string t = lower(normalize(trim(question)));
    for (const char* lead : kLeads) {
        std::string l = lead;
        if (t.compare(0, l.size(), l) != 0) continue;
        std::string rest = t.substr(l.size());
        if (!(rest.empty() || rest[0] == ' ' || rest[0] == ':')) continue;
        size_t a = 0; while (a < rest.size() && rest[a] == ':') ++a;
        rest = trim(rest.substr(a));
        while (!rest.empty() && (rest.back() == '?' || rest.back() == '.' || rest.back() == '=' || rest.back() == ' ')) rest.pop_back();
        rest = trim(rest);
        if (rest.empty()) return "";
        size_t ops = 0;
        return (syntax_ok(rest, ops) && ops >= 1) ? rest : "";
    }
    return "";
}

inline std::vector<num> numbers_in(const std::string& text) {
    std::string c = normalize(text);
    std::vector<num> out;
    size_t i = 0;
    while (i < c.size()) {
        if (is_digit(c[i])) {
            size_t st = i;
            while (i < c.size() && is_digit(c[i])) ++i;
            if (i + 1 < c.size() && c[i] == '.' && is_digit(c[i + 1])) { ++i; while (i < c.size() && is_digit(c[i])) ++i; }
            out.push_back(std::strtold(c.substr(st, i - st).c_str(), nullptr));
        } else ++i;
    }
    return out;
}

// fraction of the distinct numeric literals of expr that appear in the question; -1 when expr has no literal / cannot be read
inline double grounding(const std::string& expr, const std::string& question) {
    std::vector<Tok> toks;
    try { toks = tokenize(normalize(expr)); } catch (const Fail&) { return -1; }
    std::vector<num> lits;
    for (const Tok& k : toks) if (k.t == T::Num && std::find(lits.begin(), lits.end(), k.v) == lits.end()) lits.push_back(k.v);
    if (lits.empty()) return -1;
    std::vector<num> nums = numbers_in(question);
    size_t found = 0;
    for (num l : lits) if (std::find(nums.begin(), nums.end(), l) != nums.end()) ++found;
    return double(found) / double(lits.size());
}

struct Outcome {
    std::string verdict = "not_checkable", method = "none", computed;
    std::vector<std::string> matching, evidence;
};

inline Outcome not_checkable(const std::string& why) { Outcome o; o.evidence.push_back(why); return o; }

inline bool option_values(const std::vector<std::string>& texts, std::vector<num>& vals, std::string& why) {
    std::string unit0;
    for (size_t i = 0; i < 4; ++i) {
        num v; std::string unit, w;
        if (!option_value(texts[i], v, unit, w)) { why = std::string("option ") + kLetters[i] + ": " + w; return false; }
        if (i == 0) unit0 = unit; else if (unit != unit0) { why = "the options use different units"; return false; }
        vals.push_back(v);
    }
    return true;
}

inline Outcome finish(Outcome o, const std::string& proposed) {
    o.verdict = (o.matching.size() == 1 && o.matching[0] == proposed) ? "confirmed" : "contradicted";
    return o;
}

inline Outcome value_outcome(const std::string& expr, const std::vector<std::string>& texts, const std::string& proposed, const char* method, const std::string* ground_in) {
    if (ground_in) {
        double g = grounding(expr, *ground_in);
        if (!(g >= 0.5)) return not_checkable("the check uses numbers that do not appear in the question, so it cannot be tied to this question");
    }
    Value1 r;
    try { r = evaluate(expr); } catch (const Fail& f) { return not_checkable("the expression cannot be evaluated: " + f.why); }
    if (r.used) return not_checkable("the expression contains a variable");
    std::vector<num> vals; std::string why;
    if (!option_values(texts, vals, why)) return not_checkable(why);
    Outcome o; o.method = method; o.computed = fmt_num(r.v);
    o.evidence.push_back(trim(expr) + " = " + o.computed);
    for (size_t i = 0; i < 4; ++i) {
        o.evidence.push_back(std::string("option ") + kLetters[i] + " = " + fmt_num(vals[i]));
        if (close(vals[i], r.v)) o.matching.push_back(kLetters[i]);
    }
    if (o.matching.empty()) o.evidence.push_back("no option equals the computed value");
    else if (o.matching.size() > 1) o.evidence.push_back("more than one option has the computed value");
    return finish(o, proposed);
}

inline Outcome equation_outcome(const std::string& eq, const std::string& var, const std::vector<std::string>& texts, const std::string& proposed, const std::string& question) {
    if (var.size() != 1 || var[0] < 'a' || var[0] > 'z') return not_checkable("invalid variable");
    size_t eqp = eq.find('=');
    if (eqp == std::string::npos || eq.find('=', eqp + 1) != std::string::npos) return not_checkable("an equation needs exactly one =");
    std::string l = eq.substr(0, eqp), r = eq.substr(eqp + 1);
    if (!(grounding(l + "+" + r, question) >= 0.5)) return not_checkable("the equation uses numbers that do not appear in the question, so it cannot be tied to this question");
    std::vector<num> vals; std::string why;
    if (!option_values(texts, vals, why)) return not_checkable(why);
    Outcome o; o.method = "equation_substitution";
    o.evidence.push_back("equation " + trim(eq) + " in " + var);
    bool used_any = false;
    for (size_t i = 0; i < 4; ++i) {
        try {
            Value1 a = evaluate(l, true, var, vals[i]), b = evaluate(r, true, var, vals[i]);
            used_any = used_any || a.used || b.used;
            o.evidence.push_back(var + " = " + fmt_num(vals[i]) + ": left " + fmt_num(a.v) + " right " + fmt_num(b.v));
            if (close(a.v, b.v)) o.matching.push_back(kLetters[i]);
        } catch (const Fail& f) { return not_checkable("the equation cannot be evaluated: " + f.why); }
    }
    if (!used_any) return not_checkable("the equation does not contain the variable");
    if (o.matching.empty()) o.evidence.push_back("no option satisfies the equation");
    else if (o.matching.size() > 1) o.evidence.push_back("more than one option satisfies the equation");
    return finish(o, proposed);
}

inline const Value* field(const Value& obj, const char* k) {
    auto it = obj.obj.find(k);
    return it == obj.obj.end() ? nullptr : &it->second;
}

inline std::string to_json(const Outcome& o) {
    auto arr = [](const std::vector<std::string>& v) {
        std::string s = "[";
        for (size_t i = 0; i < v.size(); ++i) s += (i ? "," : "") + json_escape(v[i]);
        return s + "]";
    };
    std::string s = "{\"verdict\":" + json_escape(o.verdict) + ",\"method\":" + json_escape(o.method) + ",\"matching_options\":" + arr(o.matching) + ",\"evidence\":" + arr(o.evidence);
    if (!o.computed.empty()) s += ",\"computed\":" + json_escape(o.computed);
    return s + "}";
}

// Handles answer.verify. Returns false (and sets err) for a malformed request.
inline bool verify(const Value& p, std::string& data, std::string& err) {
    if (p.type != Value::Type::Object) { err = "params are required"; return false; }
    const Value* c = field(p, "contract");
    if (!c || c->type != Value::Type::String || c->str != "answer-verify/1") { err = "params do not follow the answer-verify/1 contract"; return false; }
    const Value* q = field(p, "question_text");
    const Value* os = field(p, "options");
    const Value* pr = field(p, "proposed_answer");
    if (!q || q->type != Value::Type::String) { err = "question_text is required"; return false; }
    if (!os || os->type != Value::Type::Object) { err = "options are required"; return false; }
    if (!pr || pr->type != Value::Type::String || !(pr->str == "A" || pr->str == "B" || pr->str == "C" || pr->str == "D")) { err = "proposed_answer must be A, B, C or D"; return false; }
    std::vector<std::string> texts;
    for (const char* l : kLetters) {
        const Value* o = field(*os, l);
        if (!o || o->type != Value::Type::String) { err = "each of the options A-D is required"; return false; }
        texts.push_back(o->str);
    }
    const std::string& proposed = pr->str;
    // structure
    std::vector<std::string> norm;
    for (const auto& t : texts) {
        std::string n, w; bool sp = false;
        for (char ch : trim(t)) { if (ch == ' ' || ch == '\t' || ch == '\n') { sp = true; continue; } if (sp && !n.empty()) n += ' '; sp = false; n += ch; }
        norm.push_back(lower(n));
    }
    Outcome o;
    for (const auto& n : norm) if (n.empty()) { o.verdict = "contradicted"; o.evidence.push_back("an option is empty"); data = to_json(o); return true; }
    for (size_t i = 0; i < 4; ++i) for (size_t j = i + 1; j < 4; ++j) if (norm[i] == norm[j]) {
        o.verdict = "contradicted";
        o.evidence.push_back(std::string("options ") + kLetters[i] + " and " + kLetters[j] + " are identical");
        data = to_json(o); return true;
    }
    std::string te = text_expression(q->str);
    if (!te.empty()) { data = to_json(value_outcome(te, texts, proposed, "text_arithmetic", nullptr)); return true; }
    const Value* check = field(p, "check");
    if (!check || check->type == Value::Type::Null) { data = to_json(not_checkable("the question is not a plain calculation and no machine-checkable relation was supplied")); return true; }
    const Value* kind = field(*check, "kind");
    if (check->type != Value::Type::Object || !kind || kind->type != Value::Type::String) { data = to_json(not_checkable("unknown check kind")); return true; }
    if (kind->str == "value") {
        const Value* e = field(*check, "expression");
        if (!e || e->type != Value::Type::String) { err = "check.expression is required"; return false; }
        data = to_json(value_outcome(e->str, texts, proposed, "arithmetic_value", &q->str));
        return true;
    }
    if (kind->str == "equation") {
        const Value* e = field(*check, "equation");
        const Value* v = field(*check, "variable");
        if (!e || e->type != Value::Type::String) { err = "check.equation is required"; return false; }
        data = to_json(equation_outcome(e->str, (v && v->type == Value::Type::String) ? v->str : "x", texts, proposed, q->str));
        return true;
    }
    data = to_json(not_checkable("unknown check kind"));
    return true;
}

}  // namespace verify
}  // namespace hqm
