#include <cstdlib>
#include <iostream>
#include <string>

#include "protocol.hpp"

static int failures = 0;
#define CHECK(cond) do { if (!(cond)) { std::cerr << "FAIL " << __FILE__ << ":" << __LINE__ << "  " #cond "\n"; ++failures; } } while (0)

static std::string req(const std::string& op, const std::string& extra = "") {
    return "{\"protocol_version\":\"2\",\"request_id\":\"req-0000001\",\"task_id\":\"task-0000001\",\"operation\":\"" + op + "\"" + extra + "}";
}
static bool has(const std::string& s, const std::string& part) { return s.find(part) != std::string::npos; }

int main() {
    auto r = hqm::handle_line(req("system.ping"));
    CHECK(r.second && has(r.first, "\"pong\":true") && has(r.first, "\"request_id\":\"req-0000001\""));
    CHECK(has(hqm::handle_line(req("system.health")).first, "\"algorithms_implemented\":3"));

    auto bad = hqm::handle_line("{nope");
    CHECK(has(bad.first, "\"invalid_json\"") && has(bad.first, "\"request_id\":null"));
    CHECK(has(hqm::handle_line("[1]").first, "\"invalid_request\""));
    CHECK(has(hqm::handle_line(req("system.ping", ",\"extra\":1")).first, "\"invalid_request\""));
    CHECK(has(hqm::handle_line("{\"protocol_version\":\"1\",\"request_id\":\"req-0000001\"}").first, "\"unsupported_protocol\""));
    CHECK(has(hqm::handle_line(req("system.ping", ",\"params\":[]")).first, "\"invalid_request\""));
    CHECK(has(hqm::handle_line(req("system.ping", ",\"deadline_ms\":true")).first, "\"invalid_request\""));
    CHECK(has(hqm::handle_line(req("system.ping", ",\"deadline_ms\":0")).first, "\"invalid_request\""));
    CHECK(has(hqm::handle_line(req("system.ping", ",\"deadline_ms\":5000")).first, "\"ok\":true"));
    for (const char* op : {"verify.answer", "verification.run", "system.reboot", "question.generate"})
        CHECK(has(hqm::handle_line(req(op)).first, "\"unsupported_operation\""));
    // Output is ALWAYS valid UTF-8: a non-ASCII character in an option is reported whole, and malformed input bytes can never reach the wire.
    auto valid_utf8 = [](const std::string& t) { for (size_t i = 0; i < t.size();) { size_t n = hqm::utf8_seq_len(t, i); if (!n) return false; i += n; } return true; };
    for (const char* ch : {"\xE0\xA5\xA7", "\xC2\xBE", "\xEF\xBC\x92", "\xF0\x9F\x98\x80", "\xC2\xB0", "\xCF\x80", "\xE2\x88\x9A"}) {   // U+0967, U+00BE, U+FF12, U+1F600, degree, pi, sqrt (the rupee sign is a currency symbol, not an error)
        std::string line = std::string("{\"protocol_version\":\"2\",\"request_id\":\"req-0000002\",\"task_id\":\"task-0000002\",\"operation\":\"answer.verify\",\"params\":")
            + "{\"contract\":\"answer-verify/1\",\"question_text\":\"What is 6 x 9?\",\"options\":{\"A\":\"45\",\"B\":\"54\",\"C\":\"" + ch + "50\",\"D\":\"64\"},\"proposed_answer\":\"B\"}}";
        std::string out = hqm::handle_line(line).first;
        CHECK(valid_utf8(out));
        CHECK(has(out, std::string("unsupported character '") + ch + "'"));
    }
    CHECK(hqm::utf8_char_at("\xE2\x82\xB9x", 0) == "\xE2\x82\xB9");
    CHECK(hqm::utf8_char_at("\xE2\x82", 0) == "\xEF\xBF\xBD" && hqm::utf8_char_at("\x80", 0) == "\xEF\xBF\xBD");
    CHECK(hqm::json_escape(std::string("a\xE2\x82") + "b") == std::string("\"a\xEF\xBF\xBD\xEF\xBF\xBD") + "b\"");      // truncated sequence -> U+FFFD per bad byte
    CHECK(hqm::json_escape("\xC0\xAF") == "\"\xEF\xBF\xBD\xEF\xBF\xBD\"");                           // overlong "/" is refused
    CHECK(hqm::json_escape("\xED\xA0\x80") == "\"\xEF\xBF\xBD\xEF\xBF\xBD\xEF\xBF\xBD\"");      // UTF-16 surrogate is refused
    CHECK(hqm::json_escape("\xF4\x90\x80\x80").find("\xF4") == std::string::npos);                       // above U+10FFFF
    CHECK(hqm::json_escape("\xE2\x82\xB9 \"q\" \\ \n") == "\"\xE2\x82\xB9 \\\"q\\\" \\\\ \\n\"");  // valid text is untouched
    auto sd = hqm::handle_line(req("system.shutdown"));
    CHECK(!sd.second && has(sd.first, "\"stopping\":true"));

    if (failures) { std::cerr << failures << " check(s) failed\n"; return 1; }
    std::cout << "all C++ protocol checks passed\n";
    return 0;
}
