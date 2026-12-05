// Real-image tests: run the engine handlers over the generated fixtures in shared/fixtures.
#undef NDEBUG
#include <cassert>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <opencv2/imgcodecs.hpp>

#include "engine_util.hpp"
#include "image_engine.hpp"

namespace fs = std::filesystem;
static hqm::EngineInfo kInfo = hqm::make_image_engine();
static bool has(const std::string& h, const std::string& n) { return h.find(n) != std::string::npos; }
static std::string call(const std::string& op, const std::string& file, const std::string& params = "{}") {
    std::string refs = file.empty() ? "[]" : "[{\"id\":\"in\",\"kind\":\"file\",\"path\":\"" + file + "\"}]";
    return hqm::handle_line(kInfo, "{\"protocol_version\":\"1\",\"request_id\":\"req-0000001\",\"job_id\":\"job-0000001\",\"operation\":\"" + op +
                                       "\",\"input\":{\"refs\":" + refs + ",\"params\":" + params + "}}");
}
static double after(const std::string& s, const std::string& key) {
    auto p = s.find(key); assert(p != std::string::npos); return std::stod(s.substr(p + key.size()));
}

int main() {
    fs::path work = fs::temp_directory_path() / "hqm_img_test";
    fs::remove_all(work);
    fs::create_directories(work / "in");
    for (auto& f : fs::directory_iterator(HQM_FIXTURES_DIR)) if (f.path().extension() == ".png") fs::copy_file(f.path(), work / "in" / f.path().filename());
    setenv("HYBRID_WORK_DIR", work.c_str(), 1);

    // --- preprocess: skewed page gets straightened, original is untouched ---
    std::string before = hqm::sha256_file(work / "in/skewed_en.png");
    std::string r = call("preprocess_image", "in/skewed_en.png");
    assert(has(r, "\"ok\":true") && has(r, "\"deskew\""));
    double angle = after(r, "\"deskew_deg\":");
    assert(std::abs(angle + 4.0) < 0.7);  // image was rotated 4 deg counter-clockwise -> correction is about -4
    assert(hqm::sha256_file(work / "in/skewed_en.png") == before && has(r, "\"preserved\":true"));
    assert(has(r, "\"output_refs\":[{\"id\":\"processed\"") && has(r, "\"sha256\":\""));
    cv::Mat out = cv::imread((work / "jobs/job-0000001/image-processing/processed/skewed_en-pre.png").string(), cv::IMREAD_GRAYSCALE);
    assert(!out.empty());

    // --- deskewing an already straight page does nothing; binarize produces a 2-level image ---
    r = call("preprocess_image", "in/bn_en_line.png", "{\"profile\":\"conservative\",\"binarize\":true,\"binarize_method\":\"otsu\"}");
    assert(has(r, "\"ok\":true") && has(r, "no significant skew") && has(r, "binarize_otsu"));
    cv::Mat b = cv::imread((work / "jobs/job-0000001/image-processing/processed/bn_en_line-pre.png").string(), cv::IMREAD_GRAYSCALE);
    for (int y = 0; y < b.rows; y += 7) for (int x = 0; x < b.cols; x += 7) assert(b.at<uchar>(y, x) == 0 || b.at<uchar>(y, x) == 255);
    assert(has(r, "\"text_regions\":[{"));

    // --- rotation: explicit 90 degrees swaps dimensions ---
    r = call("preprocess_image", "in/en_math.png", "{\"rotate_deg\":90,\"min_long_side\":10}");
    assert(has(r, "\"rotate_90\"") && has(r, "\"rotate_deg\":90"));

    // --- diagrams: three shapes found, plain text page has none ---
    r = call("detect_diagrams", "in/diagram_page.png");
    assert(has(r, "\"ok\":true") && has(r, "\"count\":3") && has(r, "\"kind\":\"diagram\""));
    r = call("detect_diagrams", "in/bn_en_line.png");
    assert(has(r, "\"ok\":true") && has(r, "\"count\":0"));

    // --- crop: exact size, clipping warning, validation errors ---
    r = call("crop_regions", "in/diagram_page.png", "{\"regions\":[{\"id\":\"fig1\",\"x\":100,\"y\":250,\"width\":400,\"height\":400},{\"x\":1100,\"y\":800,\"w\":500,\"h\":500}]}");
    assert(has(r, "\"ok\":true") && has(r, "\"count\":2") && has(r, "were clipped"));
    cv::Mat c = cv::imread((work / "jobs/job-0000001/image-processing/crops/diagram_page-fig1.png").string());
    assert(c.cols == 400 && c.rows == 400);
    assert(has(call("crop_regions", "in/diagram_page.png", "{\"regions\":[]}"), "\"code\":\"invalid_params\""));
    assert(has(call("crop_regions", "in/diagram_page.png", "{\"regions\":[{\"x\":5000,\"y\":5000,\"width\":10,\"height\":10}]}"), "outside the image"));
    assert(has(call("crop_regions", "in/diagram_page.png", "{\"regions\":[{\"x\":1,\"y\":1,\"width\":0,\"height\":5}]}"), "\"code\":\"invalid_params\""));

    // --- file validation and path safety ---
    std::ofstream(work / "in/fake.png") << "not an image at all";
    assert(has(call("preprocess_image", "in/fake.png"), "\"code\":\"unsupported_image_format\""));
    { std::ofstream f(work / "in/trunc.png", std::ios::binary); f << "\x89PNG\r\n\x1a\n" << "junkjunkjunk"; }
    assert(has(call("preprocess_image", "in/trunc.png"), "\"code\":\"invalid_image\""));
    assert(has(call("preprocess_image", "in/missing.png"), "\"code\":\"file_not_found\""));
    assert(has(call("preprocess_image", "../../../../../../../etc/passwd"), "\"code\":\"path_outside_workdir\""));
    assert(has(call("preprocess_image", "/etc/passwd"), "\"code\":\"path_outside_workdir\""));
    assert(has(call("preprocess_image", ""), "\"code\":\"invalid_request\""));
    assert(has(call("preprocess_image", "in/en_math.png", "{\"profile\":\"x\"}"), "\"code\":\"invalid_params\""));
    assert(has(call("preprocess_image", "in/en_math.png", "{\"output_dir\":\"../x\"}"), "\"code\":\"path_outside_workdir\""));

    // --- blank image is reported, not "enhanced" ---
    cv::Mat blank(300, 300, CV_8UC3, cv::Scalar(255, 255, 255));
    cv::imwrite((work / "in/blank.png").string(), blank);
    r = call("preprocess_image", "in/blank.png");
    assert(has(r, "\"blank\":true") && has(r, "looks blank"));

    std::cout << "all image-processing tests passed\n";
    fs::remove_all(work);
    return 0;
}
