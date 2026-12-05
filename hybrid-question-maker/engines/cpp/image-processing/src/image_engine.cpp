// Image processing engine (OpenCV C++): preprocess_image, crop_regions, detect_diagrams.
// The original image is never modified: every result is written to a new file in the work directory.
#include "image_engine.hpp"

#include <algorithm>
#include <cmath>
#include <opencv2/imgcodecs.hpp>
#include <opencv2/imgproc.hpp>
#include <opencv2/photo.hpp>

#include "engine_util.hpp"

namespace hqm {
namespace {

constexpr const char* kName = "image-processing";
constexpr const char* kVersion = "0.2.0";
constexpr uintmax_t kMaxFileBytes = 64ull * 1024 * 1024;
constexpr double kMaxPixels = 60e6;
constexpr int kMaxRegions = 500;

struct Region { int x, y, w, h; std::string kind; double score; };

std::string region_json(const Region& r, const std::string& id) {
    return "{\"id\":" + json_escape(id) + ",\"x\":" + std::to_string(r.x) + ",\"y\":" + std::to_string(r.y) + ",\"width\":" +
           std::to_string(r.w) + ",\"height\":" + std::to_string(r.h) + ",\"kind\":" + json_escape(r.kind) + ",\"score\":" + jnum(r.score) + "}";
}

std::string detect_format(const fs::path& p) {
    std::ifstream in(p, std::ios::binary);
    unsigned char b[12] = {0};
    in.read(reinterpret_cast<char*>(b), 12);
    if (b[0] == 0x89 && b[1] == 'P' && b[2] == 'N' && b[3] == 'G') return "png";
    if (b[0] == 0xFF && b[1] == 0xD8 && b[2] == 0xFF) return "jpeg";
    if (b[0] == 'B' && b[1] == 'M') return "bmp";
    if ((b[0] == 'I' && b[1] == 'I' && b[2] == 42 && b[3] == 0) || (b[0] == 'M' && b[1] == 'M' && b[2] == 0 && b[3] == 42)) return "tiff";
    if (std::string(reinterpret_cast<char*>(b), 4) == "RIFF" && std::string(reinterpret_cast<char*>(b) + 8, 4) == "WEBP") return "webp";
    return "";
}

struct Loaded { cv::Mat bgr; std::string format; fs::path path; std::string rel; };

Loaded load_input(const Value& req) {
    std::string rel = first_file_ref_path(req);
    if (rel.empty()) throw EngineError("invalid_request", "A file reference to an image is required in input.refs");
    fs::path p = resolve_path(rel, true);
    uintmax_t size = fs::file_size(p);
    if (size == 0) throw EngineError("invalid_image", "The file is empty");
    if (size > kMaxFileBytes) throw EngineError("file_too_large", "Image file exceeds the size limit");
    std::string fmt = detect_format(p);
    if (fmt.empty()) throw EngineError("unsupported_image_format", "Supported formats: PNG, JPEG, BMP, TIFF, WebP");
    cv::Mat img;
    try { img = cv::imread(p.string(), cv::IMREAD_UNCHANGED); } catch (const cv::Exception&) {}
    if (img.empty()) throw EngineError("invalid_image", "The image could not be decoded (corrupt file)");
    if (double(img.cols) * img.rows > kMaxPixels) throw EngineError("image_too_large", "Image exceeds the pixel limit");
    cv::Mat bgr;
    if (img.depth() != CV_8U) { cv::Mat tmp; img.convertTo(tmp, CV_8U, img.depth() == CV_16U ? 1.0 / 257.0 : 1.0); img = tmp; }
    if (img.channels() == 1) cv::cvtColor(img, bgr, cv::COLOR_GRAY2BGR);
    else if (img.channels() == 4) {  // composite on white so transparent areas do not become black
        std::vector<cv::Mat> ch; cv::split(img, ch);
        cv::Mat a; ch[3].convertTo(a, CV_32F, 1.0 / 255.0);
        std::vector<cv::Mat> out(3);
        for (int i = 0; i < 3; ++i) { cv::Mat c; ch[i].convertTo(c, CV_32F); out[i] = c.mul(a) + 255.0f * (1.0f - a); }
        cv::Mat merged; cv::merge(out, merged); merged.convertTo(bgr, CV_8UC3);
    } else bgr = img;
    return {bgr, fmt, p, rel};
}

cv::Mat to_gray(const cv::Mat& bgr) { cv::Mat g; cv::cvtColor(bgr, g, cv::COLOR_BGR2GRAY); return g; }
cv::Mat ink_mask(const cv::Mat& gray) {
    cv::Mat bin; cv::threshold(gray, bin, 0, 255, cv::THRESH_BINARY_INV | cv::THRESH_OTSU);
    return bin;
}

cv::Mat rotate_expand(const cv::Mat& src, double angle_deg, double border) {
    cv::Point2f c(src.cols / 2.0f, src.rows / 2.0f);
    cv::Mat M = cv::getRotationMatrix2D(c, angle_deg, 1.0);
    double cs = std::abs(M.at<double>(0, 0)), sn = std::abs(M.at<double>(0, 1));
    int nw = int(std::ceil(src.rows * sn + src.cols * cs)), nh = int(std::ceil(src.rows * cs + src.cols * sn));
    M.at<double>(0, 2) += nw / 2.0 - c.x;
    M.at<double>(1, 2) += nh / 2.0 - c.y;
    cv::Mat out;
    cv::warpAffine(src, out, M, cv::Size(nw, nh), cv::INTER_CUBIC, cv::BORDER_CONSTANT, cv::Scalar::all(border));
    return out;
}

double profile_score(const cv::Mat& bin, double angle) {
    cv::Mat r = rotate_expand(bin, angle, 0);
    cv::Mat rows; cv::reduce(r, rows, 1, cv::REDUCE_SUM, CV_32F);
    cv::Scalar mean, sd; cv::meanStdDev(rows, mean, sd);
    return sd[0];
}

// Projection-profile skew estimate in degrees (angle to pass to rotate_expand to straighten the text).
double estimate_skew(const cv::Mat& gray, double max_angle, double* confidence) {
    cv::Mat small = gray;
    double s = 1000.0 / std::max(gray.cols, gray.rows);
    if (s < 1.0) cv::resize(gray, small, cv::Size(), s, s, cv::INTER_AREA);
    cv::Mat bin = ink_mask(small);
    if (cv::countNonZero(bin) < 50) { if (confidence) *confidence = 0; return 0; }
    double best = 0, best_s = -1, base = profile_score(bin, 0);
    for (double a = -max_angle; a <= max_angle + 1e-9; a += 0.5) { double sc = profile_score(bin, a); if (sc > best_s) { best_s = sc; best = a; } }
    double fine = best;
    for (double a = best - 0.5; a <= best + 0.5 + 1e-9; a += 0.1) { double sc = profile_score(bin, a); if (sc > best_s) { best_s = sc; fine = a; } }
    if (confidence) *confidence = base > 0 ? best_s / base : 1.0;
    return fine;
}

// Heuristic only: text lines are strongly horizontal in the row profile. A page rotated by 90 degrees shows the opposite.
bool rotated_90_suspected(const cv::Mat& gray) {
    cv::Mat small = gray; double s = 800.0 / std::max(gray.cols, gray.rows);
    if (s < 1.0) cv::resize(gray, small, cv::Size(), s, s, cv::INTER_AREA);
    cv::Mat bin = ink_mask(small), rows, cols;
    cv::reduce(bin, rows, 1, cv::REDUCE_SUM, CV_32F); cv::reduce(bin, cols, 0, cv::REDUCE_SUM, CV_32F);
    cv::Scalar m1, s1, m2, s2; cv::meanStdDev(rows, m1, s1); cv::meanStdDev(cols, m2, s2);
    return s1[0] > 0 && s2[0] > 1.6 * s1[0];
}

double blur_metric(const cv::Mat& gray) { cv::Mat l; cv::Laplacian(gray, l, CV_64F); cv::Scalar m, sd; cv::meanStdDev(l, m, sd); return sd[0] * sd[0]; }

std::vector<Region> detect_regions(const cv::Mat& gray, double* median_h_out = nullptr) {
    const int W = gray.cols, H = gray.rows;
    std::vector<Region> out;
    cv::Mat bin = ink_mask(gray), labels, stats, cents;
    int n = cv::connectedComponentsWithStats(bin, labels, stats, cents, 8, CV_32S);
    std::vector<int> hs;
    for (int i = 1; i < n; ++i) {
        int w = stats.at<int>(i, cv::CC_STAT_WIDTH), h = stats.at<int>(i, cv::CC_STAT_HEIGHT), a = stats.at<int>(i, cv::CC_STAT_AREA);
        if (a >= 8 && h < 0.25 * H && w < 0.6 * W) hs.push_back(h);
    }
    double median_h = 20;
    if (!hs.empty()) { std::nth_element(hs.begin(), hs.begin() + hs.size() / 2, hs.end()); median_h = std::max(8, hs[hs.size() / 2]); }
    if (median_h_out) *median_h_out = median_h;

    // seeds: connected line-art much larger than a text character in BOTH directions (rules/underlines are wide but flat)
    int gap = int(std::max(median_h, 0.01 * std::max(W, H)));
    cv::Mat mask = cv::Mat::zeros(H, W, CV_8U);
    int seeds = 0;
    for (int i = 1; i < n; ++i) {
        int x = stats.at<int>(i, cv::CC_STAT_LEFT), y = stats.at<int>(i, cv::CC_STAT_TOP), w = stats.at<int>(i, cv::CC_STAT_WIDTH),
            h = stats.at<int>(i, cv::CC_STAT_HEIGHT), a = stats.at<int>(i, cv::CC_STAT_AREA);
        if (h >= 3 * median_h && w >= 3 * median_h && a >= 30) {
            cv::rectangle(mask, cv::Rect(std::max(0, x - gap), std::max(0, y - gap), std::min(W, x + w + gap) - std::max(0, x - gap),
                                         std::min(H, y + h + gap) - std::max(0, y - gap)), 255, cv::FILLED);
            ++seeds;
        }
    }
    int min_side = int(std::max(40.0, 0.04 * std::min(W, H)));
    if (seeds) {
        std::vector<std::vector<cv::Point>> cs; cv::findContours(mask, cs, cv::RETR_EXTERNAL, cv::CHAIN_APPROX_SIMPLE);
        for (auto& c : cs) {
            cv::Rect box = cv::boundingRect(c);
            int x0 = W, y0 = H, x1 = 0, y1 = 0; double ink = 0;
            for (int i = 1; i < n; ++i) {  // union with every component (labels, arrows) whose centre lies inside the merged zone
                int x = stats.at<int>(i, cv::CC_STAT_LEFT), y = stats.at<int>(i, cv::CC_STAT_TOP), w = stats.at<int>(i, cv::CC_STAT_WIDTH),
                    h = stats.at<int>(i, cv::CC_STAT_HEIGHT);
                if (box.contains(cv::Point(x + w / 2, y + h / 2))) {
                    x0 = std::min(x0, x); y0 = std::min(y0, y); x1 = std::max(x1, x + w); y1 = std::max(y1, y + h);
                    ink += stats.at<int>(i, cv::CC_STAT_AREA);
                }
            }
            if (x1 <= x0 || y1 <= y0) continue;
            int w = x1 - x0, h = y1 - y0;
            double aspect = double(w) / h;
            if (w < min_side || h < min_side || aspect > 12 || aspect < 1.0 / 12) continue;
            out.push_back({x0, y0, w, h, "diagram", std::min(1.0, ink / (double(w) * h) * 8 + 0.3)});
        }
    }
    // photographs / halftones: blocks where most pixels are mid-gray (anti-aliased text is mostly near-binary)
    const int B = 24;
    cv::Mat blocks = cv::Mat::zeros((H + B - 1) / B, (W + B - 1) / B, CV_8U);
    for (int by = 0; by < blocks.rows; ++by)
        for (int bx = 0; bx < blocks.cols; ++bx) {
            cv::Rect r(bx * B, by * B, std::min(B, W - bx * B), std::min(B, H - by * B));
            cv::Mat roi = gray(r), mid; cv::inRange(roi, 40, 215, mid);
            if (cv::countNonZero(mid) > 0.55 * r.area()) blocks.at<uchar>(by, bx) = 255;
        }
    cv::morphologyEx(blocks, blocks, cv::MORPH_CLOSE, cv::getStructuringElement(cv::MORPH_RECT, cv::Size(3, 3)));
    std::vector<std::vector<cv::Point>> pcs; cv::findContours(blocks, pcs, cv::RETR_EXTERNAL, cv::CHAIN_APPROX_SIMPLE);
    for (auto& c : pcs) {
        cv::Rect r = cv::boundingRect(c); r = cv::Rect(r.x * B, r.y * B, std::min(W - r.x * B, r.width * B), std::min(H - r.y * B, r.height * B));
        if (r.width < 4 * B || r.height < 4 * B) continue;
        bool dup = false;
        for (auto& d : out) if ((cv::Rect(d.x, d.y, d.w, d.h) & r).area() > 0.5 * r.area()) dup = true;
        if (!dup) out.push_back({r.x, r.y, r.width, r.height, "photo", 0.7});
    }
    std::sort(out.begin(), out.end(), [](const Region& a, const Region& b) { return a.y != b.y ? a.y < b.y : a.x < b.x; });
    return out;
}

std::vector<Region> text_candidates(const cv::Mat& gray, const std::vector<Region>& figures) {
    const int W = gray.cols, H = gray.rows;
    cv::Mat bin = ink_mask(gray);
    for (auto& f : figures) cv::rectangle(bin, cv::Rect(f.x, f.y, f.w, f.h), 0, cv::FILLED);  // exclude figures
    cv::Mat joined;
    cv::morphologyEx(bin, joined, cv::MORPH_CLOSE, cv::getStructuringElement(cv::MORPH_RECT, cv::Size(std::max(15, W / 45), std::max(3, H / 250))));
    std::vector<std::vector<cv::Point>> cs; cv::findContours(joined, cs, cv::RETR_EXTERNAL, cv::CHAIN_APPROX_SIMPLE);
    std::vector<Region> out;
    for (auto& c : cs) {
        cv::Rect r = cv::boundingRect(c);
        if (r.width < 12 || r.height < 8 || r.area() < 0.0001 * W * H) continue;
        out.push_back({r.x, r.y, r.width, r.height, "text_candidate", 1.0});
    }
    std::sort(out.begin(), out.end(), [](const Region& a, const Region& b) { return a.y != b.y ? a.y < b.y : a.x < b.x; });
    if (out.size() > 300) out.resize(300);
    return out;
}

std::string png_write(const cv::Mat& img, const fs::path& path) {
    fs::create_directories(path.parent_path());
    if (!cv::imwrite(path.string(), img, {cv::IMWRITE_PNG_COMPRESSION, 3})) throw EngineError("output_write_failed", "Could not write the output image", true);
    return path.string();
}

std::string safe_stem(const std::string& rel) {
    std::string s = fs::path(rel).stem().string(), o;
    for (char c : s) o += (std::isalnum(static_cast<unsigned char>(c)) || c == '-' || c == '_') ? c : '_';
    return o.empty() ? "image" : o.substr(0, 60);
}

// ---------------------------------------------------------------------------------------------
Result preprocess_image(const Value& req) {
    Loaded in = load_input(req);
    std::string profile = param_str(req, "profile", "ocr");
    if (profile != "ocr" && profile != "conservative" && profile != "binary")
        throw EngineError("invalid_params", "profile must be ocr, conservative or binary");
    bool denoise = param_bool(req, "denoise", profile == "ocr");
    bool deskew = param_bool(req, "deskew", true);
    bool contrast = param_bool(req, "enhance_contrast", true);
    bool binarize = param_bool(req, "binarize", profile == "binary");
    double max_skew = param_num(req, "max_skew_deg", 15);
    double rotate = param_num(req, "rotate_deg", 0);
    double min_long = param_num(req, "min_long_side", 1000), max_long = param_num(req, "max_long_side", 4000);
    std::string bin_method = param_str(req, "binarize_method", "adaptive");
    if (std::fmod(rotate, 90.0) != 0) throw EngineError("invalid_params", "rotate_deg must be a multiple of 90");
    if (max_skew < 0 || max_skew > 45) throw EngineError("invalid_params", "max_skew_deg must be between 0 and 45");
    if (bin_method != "adaptive" && bin_method != "otsu") throw EngineError("invalid_params", "binarize_method must be adaptive or otsu");

    Result res; std::vector<std::string> applied, skipped;
    cv::Mat gray = to_gray(in.bgr);
    const cv::Size orig = gray.size();
    double stddev_before; { cv::Scalar m, s; cv::meanStdDev(gray, m, s); stddev_before = s[0]; }
    double blur_before = blur_metric(gray);
    bool blank = stddev_before < 3.0;
    bool r90 = rotated_90_suspected(gray);
    applied.push_back("grayscale");

    int rot = ((int(rotate) % 360) + 360) % 360;
    if (rot == 90) cv::rotate(gray, gray, cv::ROTATE_90_CLOCKWISE);
    else if (rot == 180) cv::rotate(gray, gray, cv::ROTATE_180);
    else if (rot == 270) cv::rotate(gray, gray, cv::ROTATE_90_COUNTERCLOCKWISE);
    if (rot) applied.push_back("rotate_" + std::to_string(rot));

    double scale = 1.0, long_side = std::max(gray.cols, gray.rows);
    if (long_side < min_long) scale = std::min(3.0, min_long / long_side);
    else if (long_side > max_long) scale = max_long / long_side;
    if (std::abs(scale - 1.0) > 1e-6) {
        cv::resize(gray, gray, cv::Size(), scale, scale, scale > 1 ? cv::INTER_CUBIC : cv::INTER_AREA);
        applied.push_back(scale > 1 ? "upscale" : "downscale");
    }
    if (denoise) {
        if (double(gray.cols) * gray.rows > 12e6) skipped.push_back("denoise (image over 12 megapixels)");
        else { cv::Mat d; cv::fastNlMeansDenoising(gray, d, float(param_num(req, "denoise_strength", 5)), 7, 21); gray = d; applied.push_back("denoise"); }
    }
    double skew = 0, conf = 0;
    if (deskew && !blank) {
        skew = estimate_skew(gray, max_skew, &conf);
        if (std::abs(skew) >= 0.3 && conf > 1.02) { gray = rotate_expand(gray, skew, 255); applied.push_back("deskew"); }
        else { skipped.push_back("deskew (no significant skew)"); skew = 0; }
    }
    if (contrast && !blank) {
        cv::Ptr<cv::CLAHE> clahe = cv::createCLAHE(2.0, cv::Size(8, 8)); cv::Mat e; clahe->apply(gray, e); gray = e; applied.push_back("contrast_clahe");
    }
    if (binarize && !blank) {
        cv::Mat b;
        if (bin_method == "otsu") cv::threshold(gray, b, 0, 255, cv::THRESH_BINARY | cv::THRESH_OTSU);
        else { int bs = std::clamp(std::min(gray.cols, gray.rows) / 25, 15, 99) | 1; cv::adaptiveThreshold(gray, b, 255, cv::ADAPTIVE_THRESH_GAUSSIAN_C, cv::THRESH_BINARY, bs, 10); }
        gray = b; applied.push_back("binarize_" + bin_method);
    }

    fs::path out_dir = make_output_dir(req, kName) / "processed";
    fs::path out = out_dir / (safe_stem(in.rel) + "-pre.png");
    if (fs::exists(out) && fs::equivalent(out, in.path)) throw EngineError("invalid_params", "Output would overwrite the source image");
    png_write(gray, out);

    std::vector<Region> figs = detect_regions(gray), texts;
    if (param_bool(req, "find_text_regions", true) && !blank) texts = text_candidates(gray, figs);
    double stddev_after; { cv::Scalar m, s; cv::meanStdDev(gray, m, s); stddev_after = s[0]; }

    std::string d = "{\"source\":{\"path\":" + json_escape(in.rel) + ",\"format\":" + json_escape(in.format) + ",\"width\":" + std::to_string(orig.width) +
        ",\"height\":" + std::to_string(orig.height) + ",\"preserved\":true},\"processed\":{\"ref_id\":\"processed\",\"width\":" + std::to_string(gray.cols) +
        ",\"height\":" + std::to_string(gray.rows) + "},\"profile\":" + json_escape(profile) + ",\"applied_steps\":" + json_array(applied) +
        ",\"skipped_steps\":" + json_array(skipped) + ",\"transform\":{\"scale\":" + jnum(scale, 4) + ",\"rotate_deg\":" + std::to_string(rot) +
        ",\"deskew_deg\":" + jnum(skew, 2) + "},\"quality\":{\"blank\":" + jbool(blank) + ",\"contrast_stddev_before\":" + jnum(stddev_before, 2) +
        ",\"contrast_stddev_after\":" + jnum(stddev_after, 2) + ",\"sharpness_before\":" + jnum(blur_before, 1) +
        ",\"rotated_90_suspected\":" + jbool(r90) + ",\"skew_confidence\":" + jnum(conf, 3) + "},\"text_regions\":[";
    for (size_t i = 0; i < texts.size(); ++i) { char id[32]; std::snprintf(id, sizeof id, "t%04zu", i + 1); d += (i ? "," : "") + region_json(texts[i], id); }
    d += "],\"figure_regions\":[";
    for (size_t i = 0; i < figs.size(); ++i) { char id[32]; std::snprintf(id, sizeof id, "f%04zu", i + 1); d += (i ? "," : "") + region_json(figs[i], id); }
    d += "]}";
    res.data = d;
    res.output_refs.push_back(file_ref_json("processed", out, "image/png"));
    if (blank) res.warnings.push_back("image looks blank (almost no contrast); enhancement steps were skipped");
    if (r90) res.warnings.push_back("text lines look rotated by 90 degrees; pass rotate_deg 90 or 270 (direction is not guessed) or let the OCR engine detect orientation");
    return res;
}

struct Box { std::string id; int x, y, w, h; };

Result crop_regions(const Value& req) {
    Loaded in = load_input(req);
    const Value* p = params_of(req); const Value* regs = p ? member(*p, "regions") : nullptr;
    if (!regs || regs->type != Value::Type::Array || regs->arr.empty()) throw EngineError("invalid_params", "params.regions must be a non-empty array");
    if (regs->arr.size() > size_t(kMaxRegions)) throw EngineError("invalid_params", "Too many regions (max 500)");
    int pad = int(param_num(req, "padding", 0));
    if (pad < 0 || pad > 500) throw EngineError("invalid_params", "padding must be between 0 and 500");
    auto num = [](const Value& o, const char* a, const char* b = nullptr) -> double {
        const Value* v = member(o, a); if (!v && b) v = member(o, b);
        if (!v || v->type != Value::Type::Number) return std::nan("");
        return std::stod(v->str);
    };
    fs::path out_dir = make_output_dir(req, kName) / "crops";
    fs::create_directories(out_dir);
    Result res; std::string items = "["; int count = 0, clipped = 0;
    for (size_t i = 0; i < regs->arr.size(); ++i) {
        const Value& o = regs->arr[i];
        double x = num(o, "x"), y = num(o, "y"), w = num(o, "width", "w"), h = num(o, "height", "h");
        if (std::isnan(x) || std::isnan(y) || std::isnan(w) || std::isnan(h) || w < 1 || h < 1)
            throw EngineError("invalid_params", "Region " + std::to_string(i) + " needs numeric x, y, width, height (width/height >= 1)");
        const Value* idv = member(o, "id");
        std::string id = (idv && idv->type == Value::Type::String) ? idv->str : "r" + std::to_string(i + 1);
        std::string clean; for (char c : id) clean += (std::isalnum(static_cast<unsigned char>(c)) || c == '-' || c == '_') ? c : '_';
        if (clean.empty() || clean.size() > 40) throw EngineError("invalid_params", "Region id must be 1-40 characters");
        cv::Rect want(int(x) - pad, int(y) - pad, int(w) + 2 * pad, int(h) + 2 * pad), box = want & cv::Rect(0, 0, in.bgr.cols, in.bgr.rows);
        if (box.width < 1 || box.height < 1) throw EngineError("invalid_params", "Region " + std::to_string(i) + " lies outside the image");
        if (box != want) ++clipped;
        fs::path out = out_dir / (safe_stem(in.rel) + "-" + clean + ".png");
        png_write(in.bgr(box), out);
        res.output_refs.push_back(file_ref_json("crop-" + clean, out, "image/png"));
        items += std::string(count++ ? "," : "") + "{\"id\":" + json_escape(id) + ",\"ref_id\":" + json_escape(("crop-" + clean).substr(0, 64)) + ",\"x\":" + std::to_string(box.x) +
                 ",\"y\":" + std::to_string(box.y) + ",\"width\":" + std::to_string(box.width) + ",\"height\":" + std::to_string(box.height) + "}";
    }
    res.data = "{\"source\":{\"path\":" + json_escape(in.rel) + ",\"width\":" + std::to_string(in.bgr.cols) + ",\"height\":" + std::to_string(in.bgr.rows) +
               ",\"preserved\":true},\"crops\":" + items + "],\"count\":" + std::to_string(count) + "}";
    if (clipped) res.warnings.push_back(std::to_string(clipped) + " region(s) were clipped to the image bounds");
    return res;
}

Result detect_diagrams(const Value& req) {
    Loaded in = load_input(req);
    cv::Mat gray = to_gray(in.bgr);
    double mh = 0;
    auto regs = detect_regions(gray, &mh);
    Result res;
    std::string items = "[";
    for (size_t i = 0; i < regs.size(); ++i) { char id[32]; std::snprintf(id, sizeof id, "f%04zu", i + 1); items += (i ? "," : "") + region_json(regs[i], id); }
    res.data = "{\"source\":{\"path\":" + json_escape(in.rel) + ",\"width\":" + std::to_string(gray.cols) + ",\"height\":" + std::to_string(gray.rows) +
               "},\"regions\":" + items + "],\"count\":" + std::to_string(regs.size()) + ",\"median_text_height\":" + jnum(mh, 1) + ",\"method\":\"connected-component line-art + mid-tone block heuristics\"}";
    res.warnings.push_back("heuristic detection: verify regions before relying on them (small or text-like figures can be missed)");
    return res;
}

}  // namespace

EngineInfo make_image_engine() {
    EngineInfo info{kName, kVersion, {"describe", "ping", "preprocess_image", "crop_regions", "detect_diagrams"}, {}, {}};
    info.handlers["preprocess_image"] = preprocess_image;
    info.handlers["crop_regions"] = crop_regions;
    info.handlers["detect_diagrams"] = detect_diagrams;
    return info;
}

}  // namespace hqm
