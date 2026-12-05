// Dependency-free tests (plain asserts; built and run through CTest).
#undef NDEBUG
#include <cassert>
#include <iostream>
#include <sstream>

#include "engine_protocol.hpp"

static const hqm::EngineInfo kInfo{"test-engine", "0.1.0", {"describe", "ping"}, {"planned_op"}};
static const char* kIds = "\"protocol_version\":\"1\",\"request_id\":\"req-0000001\",\"job_id\":\"job-0000001\"";

static std::string call(const std::string& body) { return hqm::handle_line(kInfo, "{" + std::string(kIds) + "," + body + "}"); }
static bool has(const std::string& hay, const std::string& needle) { return hay.find(needle) != std::string::npos; }

int main() {
    assert(has(call("\"operation\":\"ping\""), "\"data\":{\"pong\":true}"));
    assert(has(call("\"operation\":\"ping\""), "\"status\":\"succeeded\",\"ok\":true"));
    assert(has(call("\"operation\":\"describe\""), "\"planned_operations\":[\"planned_op\"]"));
    assert(has(call("\"operation\":\"planned_op\""), "\"code\":\"not_implemented\""));
    assert(has(call("\"operation\":\"nope_nope\""), "\"code\":\"unknown_operation\""));
    assert(has(call("\"operation\":\"Bad Op\""), "\"code\":\"invalid_request\""));
    assert(has(hqm::handle_line(kInfo, "{bad"), "\"code\":\"invalid_json\""));
    assert(has(hqm::handle_line(kInfo, "[1]"), "\"code\":\"invalid_request\""));
    assert(has(hqm::handle_line(kInfo, "{\"protocol_version\":\"2\"}"), "\"code\":\"unsupported_protocol\""));
    // nested "operation" must not be mistaken for the top-level one; unicode escapes parse
    assert(has(call("\"operation\":\"ping\",\"input\":{\"params\":{\"operation\":\"x\",\"t\":\"\\u00e9\\ud83d\\ude00\"}}"), "\"ok\":true"));
    // ids are echoed, failed responses carry null for unknown ids
    assert(has(call("\"operation\":\"ping\""), "\"request_id\":\"req-0000001\""));
    assert(has(hqm::handle_line(kInfo, "{bad"), "\"request_id\":null"));
    // trailing garbage and truncated documents are rejected
    assert(has(hqm::handle_line(kInfo, "{} x"), "\"code\":\"invalid_json\""));
    assert(has(hqm::handle_line(kInfo, "{\"a\":"), "\"code\":\"invalid_json\""));
    // serve loop: one response line per non-blank request line
    std::istringstream in(std::string("{") + kIds + ",\"operation\":\"ping\"}\n\n{" + kIds + ",\"operation\":\"describe\"}\n");
    std::ostringstream out;
    hqm::serve(kInfo, in, out);
    int lines = 0; for (char c : out.str()) lines += (c == '\n');
    assert(lines == 2);
    std::cout << "all protocol tests passed\n";
    return 0;
}
