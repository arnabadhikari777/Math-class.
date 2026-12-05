// Real OCR tests on generated Bengali / English / math images (no mocks). Needs tesseract data: ben, eng (osd optional).
#undef NDEBUG
#include <cassert>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <vector>

#include "engine_util.hpp"
#include "ocr_engine.hpp"

namespace fs = std::filesystem;
static hqm::EngineInfo kInfo = hqm::make_ocr_engine();
static bool has(const std::string& h, const std::string& n) { return h.find(n) != std::string::npos; }
static std::string call(const std::string& op, const std::string& file, const std::string& params = "{}") {
    std::string refs = file.empty() ? "[]" : "[{\"id\":\"in\",\"kind\":\"file\",\"path\":\"" + file + "\"}]";
    return hqm::handle_line(kInfo, "{\"protocol_version\":\"1\",\"request_id\":\"req-0000001\",\"job_id\":\"job-0000001\",\"operation\":\"" + op +
                                       "\",\"input\":{\"refs\":" + refs + ",\"params\":" + params + "}}");
}
// JSON string value following `"key":"`, undoing the escapes the engine emits.
static std::string field(const std::string& s, const std::string& key, size_t from = 0) {
    auto p = s.find("\"" + key + "\":\"", from); assert(p != std::string::npos);
    p += key.size() + 4; std::string o;
    for (; p < s.size() && s[p] != '"'; ++p) { if (s[p] == '\\') { ++p; o += s[p] == 'n' ? '\n' : s[p]; } else o += s[p]; }
    return o;
}
static double number(const std::string& s, const std::string& key) { auto p = s.find("\"" + key + "\":"); assert(p != std::string::npos); return std::stod(s.substr(p + key.size() + 3)); }
static std::vector<uint32_t> cps(const std::string& s) {
    std::vector<uint32_t> o;
    for (size_t i = 0; i < s.size();) { unsigned char c = s[i]; uint32_t cp; int n;
        if (c < 0x80) { cp = c; n = 1; } else if ((c >> 5) == 6) { cp = c & 31; n = 2; } else if ((c >> 4) == 14) { cp = c & 15; n = 3; } else { cp = c & 7; n = 4; }
        for (int k = 1; k < n && i + k < s.size(); ++k) cp = (cp << 6) | (uint8_t(s[i + k]) & 63);
        if (cp != ' ' && cp != '\n') o.push_back(cp);
        i += n; }
    return o;
}
static double similarity(const std::string& a, const std::string& b) {
    auto x = cps(a), y = cps(b); std::vector<std::vector<int>> d(x.size() + 1, std::vector<int>(y.size() + 1));
    for (size_t i = 0; i <= x.size(); ++i) d[i][0] = int(i);
    for (size_t j = 0; j <= y.size(); ++j) d[0][j] = int(j);
    for (size_t i = 1; i <= x.size(); ++i) for (size_t j = 1; j <= y.size(); ++j)
        d[i][j] = std::min({d[i-1][j] + 1, d[i][j-1] + 1, d[i-1][j-1] + (x[i-1] != y[j-1])});
    size_t m = std::max(x.size(), y.size()); return m ? 1.0 - double(d[x.size()][y.size()]) / double(m) : 1.0;
}

int main() {
    fs::path work = fs::temp_directory_path() / "hqm_ocr_test"; fs::remove_all(work); fs::create_directories(work / "in");
    for (auto& f : fs::directory_iterator(HQM_FIXTURES_DIR)) if (f.path().extension() == ".png") fs::copy_file(f.path(), work / "in" / f.path().filename());
    setenv("HYBRID_WORK_DIR", work.c_str(), 1);

    // --- English ---
    std::string r = call("recognize_text", "in/en_math.png", "{\"languages\":\"eng\"}");
    assert(has(r, "\"ok\":true") && has(r, "\"lines\":[{") && has(r, "\"words\":[{") && has(r, "\"output_refs\""));
    double en = similarity(field(r, "text"), "x^2 + 5x + 6 = 0\nFind x");
    std::cout << "english-math similarity " << en << "\n";
    // --- mixed Bengali + English ---
    r = call("recognize_text", "in/bn_en_line.png", "{\"languages\":\"ben+eng\",\"page_number\":3}");
    assert(has(r, "\"ok\":true") && has(r, "\"page_number\":3") && has(r, "\"language\":\"ben+eng\""));
    std::string expect = "গণিত ক্লাস পরীক্ষা\nপ্রশ্ন ১: সমীকরণটি সমাধান করো।\nদুইটি সংখ্যার যোগফল ২০।\nMathematics Class Test Paper";
    double mixed = similarity(field(r, "text"), expect);
    std::cout << "mixed bn+en similarity " << mixed << " mean_conf " << number(r, "mean_confidence") << "\n";
    std::cout << field(r, "text") << "\n";
    assert(mixed > 0.80);                                   // real, imperfect Bengali OCR: threshold reflects measured behaviour
    assert(has(field(r, "text"), "Mathematics Class Test Paper"));
    assert(number(r, "mean_confidence") > 50 && number(r, "word_count") >= 8);
    // Bengali only
    r = call("recognize_text", "in/bn_en_line.png", "{\"languages\":\"ben\"}");
    assert(has(r, "\"ok\":true"));
    // --- regions with coordinates in the page frame ---
    r = call("recognize_text", "in/bn_en_line.png", "{\"languages\":\"eng\",\"regions\":[{\"id\":\"top\",\"x\":0,\"y\":250,\"width\":1200,\"height\":122}]}");
    assert(has(r, "\"scope\":\"regions\"") && has(r, "\"id\":\"top\"") && has(field(r, "text"), "Mathematics"));
    // --- uncertain text is identified ---
    r = call("recognize_text", "in/bn_en_line.png", "{\"languages\":\"eng\",\"min_confidence\":99}");  // eng on Bengali text: low confidence
    assert(number(r, "uncertain_words") > 0 && has(r, "\"uncertain\":true"));
    // --- auto orientation: a page rotated by 90 degrees is detected, corrected and then read ---
    r = call("recognize_text", "in/rotated_90_bn_en.png", "{\"languages\":\"ben+eng\",\"auto_orient\":true}");
    assert(has(r, "\"ok\":true"));
    if (has(r, "\"detected\":true")) {  // osd.traineddata installed
        assert(has(r, "\"applied\":true") && has(field(r, "text"), "Mathematics"));
        std::cout << "auto-orient ok, similarity " << similarity(field(r, "text"), expect) << "\n";
    }
    assert(has(call("recognize_text", "in/rotated_90_bn_en.png", "{\"languages\":\"eng\",\"auto_orient\":true,\"regions\":[{\"x\":0,\"y\":0,\"width\":50,\"height\":50}]}"), "\"code\":\"invalid_params\""));
    // --- parameter / input validation ---
    assert(has(call("recognize_text", "in/en_math.png", "{\"languages\":\"xyz\"}"), "\"code\":\"language_data_missing\""));
    assert(has(call("recognize_text", "in/en_math.png", "{\"languages\":\"E N\"}"), "\"code\":\"invalid_params\""));
    assert(has(call("recognize_text", "in/en_math.png", "{\"psm\":99}"), "\"code\":\"invalid_params\""));
    assert(has(call("recognize_text", "in/missing.png"), "\"code\":\"file_not_found\""));
    assert(has(call("recognize_text", "/etc/passwd"), "\"code\":\"path_outside_workdir\""));
    assert(has(call("recognize_text", "../../../../../../../../etc/passwd"), "\"code\":\"path_outside_workdir\""));
    assert(has(call("recognize_text", ""), "\"code\":\"invalid_request\""));
    std::ofstream(work / "in/bad.png") << "garbage";
    assert(has(call("recognize_text", "in/bad.png"), "\"code\":\"invalid_image\""));
    assert(has(call("recognize_text", "in/en_math.png", "{\"regions\":[{\"x\":9999,\"y\":9999,\"width\":5,\"height\":5}]}"), "outside the image"));

    // --- math: honest statuses, source crops kept for uncertain/unsupported ---
    r = call("recognize_math", "in/en_math.png", "{\"languages\":\"eng\"}");
    assert(has(r, "\"ok\":true") && has(r, "\"latex\":null") && has(r, "text approximation only") && has(r, "\"needs_review\":true"));
    assert(has(r, "\"source\":{\"image\":\"in/en_math.png\""));
    std::cout << "math result: " << r.substr(r.find("\"expressions\""), 400) << "\n";
    r = call("recognize_math", "in/en_math.png", "{\"languages\":\"eng\",\"whole_image\":true}");
    assert(has(r, "\"id\":\"whole\"") && has(r, "\"status\":"));
    assert(has(call("recognize_math", "in/en_math.png", "{\"languages\":\"qqq\"}"), "\"code\":\"language_data_missing\""));
    // stacked "fraction-like" content (three short lines): must not be claimed as recognised
    r = call("recognize_math", "in/bn_en_line.png", "{\"languages\":\"eng\",\"whole_image\":true}");
    assert(!has(r, "\"status\":\"approximate\""));

    std::cout << "all ocr tests passed\n";
    fs::remove_all(work);
    return 0;
}
