// Runs shared/contracts/verification-vectors.json through the real protocol entry point (the Rust engine runs the same file).
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>

#include "protocol.hpp"

static int failures = 0;
#define CHECK(cond, name) do { if (!(cond)) { std::cerr << "FAIL [" << name << "] " #cond "\n"; ++failures; } } while (0)

// Re-serialise a parsed JSON value (the parser keeps raw number text).
static std::string dump(const hqm::Value& v) {
    using T = hqm::Value::Type;
    switch (v.type) {
        case T::Null: return "null";
        case T::Bool: case T::Number: return v.str;
        case T::String: return hqm::json_escape(v.str);
        case T::Array: { std::string s = "["; for (size_t i = 0; i < v.arr.size(); ++i) s += (i ? "," : "") + dump(v.arr[i]); return s + "]"; }
        case T::Object: { std::string s = "{"; bool first = true; for (auto& kv : v.obj) { s += (first ? "" : ",") + hqm::json_escape(kv.first) + ":" + dump(kv.second); first = false; } return s + "}"; }
    }
    return "null";
}

int main() {
    std::ifstream f(VECTORS_PATH);
    if (!f) { std::cerr << "cannot open " VECTORS_PATH "\n"; return 2; }
    std::stringstream ss; ss << f.rdbuf();
    hqm::Value root;
    if (!hqm::parse_json(ss.str(), root)) { std::cerr << "vectors file is not valid JSON\n"; return 2; }
    const auto& vs = root.obj["vectors"].arr;
    CHECK(vs.size() >= 25, "vector count");
    for (const auto& v : vs) {
        const std::string name = v.obj.at("name").str;
        std::string line = "{\"protocol_version\":\"2\",\"request_id\":\"req-0000001\",\"task_id\":\"task-0000001\",\"operation\":\"answer.verify\",\"params\":" + dump(v.obj.at("params")) + "}";
        std::string resp = hqm::handle_line(line).first;
        hqm::Value r;
        CHECK(hqm::parse_json(resp, r), name);
        CHECK(r.obj["ok"].str == "true", name + " ok: " + resp);
        const auto& d = r.obj["data"];
        const auto& e = v.obj.at("expect");
        CHECK(d.obj.count("verdict") && d.obj.at("verdict").str == e.obj.at("verdict").str, name + " verdict: " + resp);
        CHECK(d.obj.count("method") && d.obj.at("method").str == e.obj.at("method").str, name + " method: " + resp);
        CHECK(d.obj.count("matching_options") && dump(d.obj.at("matching_options")) == dump(e.obj.at("matching_options")), name + " matching: " + resp);
        if (e.obj.count("computed")) CHECK(d.obj.count("computed") && d.obj.at("computed").str == e.obj.at("computed").str, name + " computed: " + resp);
        CHECK(d.obj.count("evidence") && !d.obj.at("evidence").arr.empty(), name + " evidence");
    }
    // malformed params are invalid_request, never a crash
    for (const char* p : {"{}", "{\"contract\":\"answer-verify/1\"}", "{\"contract\":\"answer-verify/1\",\"question_text\":\"q\",\"options\":{\"A\":\"1\"},\"proposed_answer\":\"A\"}",
                          "{\"contract\":\"answer-verify/1\",\"question_text\":\"q\",\"options\":{\"A\":\"1\",\"B\":\"2\",\"C\":\"3\",\"D\":\"4\"},\"proposed_answer\":\"Z\"}"}) {
        std::string resp = hqm::handle_line(std::string("{\"protocol_version\":\"2\",\"request_id\":\"req-0000001\",\"task_id\":\"task-0000001\",\"operation\":\"answer.verify\",\"params\":") + p + "}").first;
        CHECK(resp.find("\"invalid_request\"") != std::string::npos, std::string("malformed: ") + p);
    }
    CHECK(hqm::handle_line("{\"protocol_version\":\"2\",\"request_id\":\"req-0000001\",\"task_id\":\"task-0000001\",\"operation\":\"answer.verify\"}").first.find("\"invalid_request\"") != std::string::npos, "no params");
    // hostile nesting is refused without a stack overflow
    std::string deep(5000, '('), close(5000, ')');
    std::string resp = hqm::handle_line("{\"protocol_version\":\"2\",\"request_id\":\"req-0000001\",\"task_id\":\"task-0000001\",\"operation\":\"answer.verify\",\"params\":{\"contract\":\"answer-verify/1\",\"question_text\":\"A box holds 1 item. How many in 1 boxes?\",\"options\":{\"A\":\"2\",\"B\":\"3\",\"C\":\"4\",\"D\":\"5\"},\"proposed_answer\":\"A\",\"check\":{\"kind\":\"value\",\"expression\":\"" + deep + "1" + close + "\"}}}").first;
    CHECK(resp.find("\"not_checkable\"") != std::string::npos, "deep nesting");
    if (failures) { std::cerr << failures << " check(s) failed\n"; return 1; }
    std::cout << "all C++ verification vectors passed (" << vs.size() << ")\n";
    return 0;
}
