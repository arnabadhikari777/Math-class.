// OCR engine (C++): Tesseract C++ API + Leptonica. Bengali, English and mixed text; line/word results with confidences.
// Mathematics is NOT truly recognised: recognize_math returns a clearly labelled text approximation plus honest
// status per expression (approximate | uncertain | unsupported) and keeps a source image crop for later processing.
#include "ocr_engine.hpp"

#include <algorithm>
#include <cmath>
#include <leptonica/allheaders.h>
#include <memory>
#include <set>
#include <tesseract/baseapi.h>
#include <tesseract/ocrclass.h>
#include <tesseract/osdetect.h>

#include "engine_util.hpp"

namespace hqm {
namespace {

constexpr const char* kName = "ocr-engine";
constexpr const char* kVersion = "0.2.0";
constexpr double kMaxPixels = 60e6;
constexpr size_t kInlineWordLimit = 6000;

struct Word { std::string text; double conf; int x0, y0, x1, y1; };
struct Line { std::string text; double conf; int x0, y0, x1, y1; std::vector<Word> words; };

struct PixDeleter { void operator()(Pix* p) const { pixDestroy(&p); } };
using PixPtr = std::unique_ptr<Pix, PixDeleter>;

// ---- tessdata discovery -------------------------------------------------------------------------
std::vector<std::string> tessdata_dirs() {
    std::vector<std::string> d;
    if (const char* e = std::getenv("TESSDATA_PREFIX")) { d.push_back(e); d.push_back(std::string(e) + "/tessdata"); }
    if (const char* e = std::getenv("HQM_TESSDATA_DIR")) d.push_back(e);
    for (const char* c : {"/usr/share/tesseract-ocr/5/tessdata", "/usr/share/tesseract-ocr/4.00/tessdata", "/usr/share/tessdata",
                          "/usr/local/share/tessdata", "/opt/homebrew/share/tessdata"}) d.push_back(c);
    return d;
}
std::vector<std::string> languages_in(const std::string& dir) {
    std::vector<std::string> out; std::error_code ec;
    for (auto& f : fs::directory_iterator(dir, ec))
        if (f.path().extension() == ".traineddata") out.push_back(f.path().stem().string());
    std::sort(out.begin(), out.end());
    return out;
}
std::vector<std::string> split_langs(const std::string& spec) {
    std::vector<std::string> out; std::string cur;
    for (char c : spec + "+") {
        if (c == '+') { if (!cur.empty()) out.push_back(cur); cur.clear(); }
        else if (std::islower(static_cast<unsigned char>(c)) || c == '_' || std::isdigit(static_cast<unsigned char>(c))) cur += c;
        else throw EngineError("invalid_params", "languages must look like ben+eng");
    }
    if (out.empty() || out.size() > 4) throw EngineError("invalid_params", "Give between one and four languages, e.g. ben+eng");
    return out;
}
// Directory that has every requested language, or a precise error listing what is installed.
std::string find_tessdata(const std::vector<std::string>& langs) {
    std::set<std::string> everywhere;
    for (auto& dir : tessdata_dirs()) {
        auto have = languages_in(dir);
        everywhere.insert(have.begin(), have.end());
        bool all = !have.empty();
        for (auto& l : langs) if (std::find(have.begin(), have.end(), l) == have.end()) all = false;
        if (all) return dir;
    }
    std::vector<std::string> avail(everywhere.begin(), everywhere.end());
    std::string missing;
    for (auto& l : langs) if (!everywhere.count(l)) missing += (missing.empty() ? "" : ",") + l;
    throw EngineError("language_data_missing", "OCR language data not installed: " + missing + " (install tesseract-ocr-ben / tesseract-ocr-eng)", false,
                      "{\"missing\":" + json_escape(missing) + ",\"available\":" + json_array(avail) + "}");
}

// ---- input --------------------------------------------------------------------------------------
struct Input { PixPtr pix; std::string rel; fs::path path; int w, h; };
Input load_pix(const Value& req) {
    std::string rel = first_file_ref_path(req);
    if (rel.empty()) throw EngineError("invalid_request", "A file reference to an image is required in input.refs");
    fs::path p = resolve_path(rel, true);
    if (fs::file_size(p) == 0) throw EngineError("invalid_image", "The file is empty");
    PixPtr pix(pixRead(p.c_str()));
    if (!pix) throw EngineError("invalid_image", "The image could not be decoded (unsupported or corrupt file)");
    if (double(pixGetWidth(pix.get())) * pixGetHeight(pix.get()) > kMaxPixels) throw EngineError("image_too_large", "Image exceeds the pixel limit");
    if (pixGetDepth(pix.get()) == 32) pix.reset(pixRemoveAlpha(pix.release()));
    int w = int(pixGetWidth(pix.get())), h = int(pixGetHeight(pix.get()));
    return {std::move(pix), rel, p, w, h};
}

// ---- OCR core -----------------------------------------------------------------------------------
std::vector<Line> read_lines(tesseract::TessBaseAPI& api, int dx, int dy) {
    std::vector<Line> lines;
    if (api.Recognize(nullptr) != 0) throw EngineError("ocr_failed", "Tesseract failed while recognising the image", true);
    std::unique_ptr<tesseract::ResultIterator> it(api.GetIterator());
    if (!it) return lines;
    do {
        if (it->Empty(tesseract::RIL_WORD)) continue;
        if (it->IsAtBeginningOf(tesseract::RIL_TEXTLINE) || lines.empty()) lines.push_back({"", 0, 1 << 30, 1 << 30, 0, 0, {}});
        std::unique_ptr<char[]> t(it->GetUTF8Text(tesseract::RIL_WORD));
        if (!t) continue;
        std::string text = t.get();
        while (!text.empty() && std::isspace(static_cast<unsigned char>(text.back()))) text.pop_back();
        if (text.empty()) continue;
        Word w{text, double(it->Confidence(tesseract::RIL_WORD)), 0, 0, 0, 0};
        it->BoundingBox(tesseract::RIL_WORD, &w.x0, &w.y0, &w.x1, &w.y1);
        w.x0 += dx; w.x1 += dx; w.y0 += dy; w.y1 += dy;
        Line& l = lines.back();
        l.words.push_back(w);
        l.x0 = std::min(l.x0, w.x0); l.y0 = std::min(l.y0, w.y0); l.x1 = std::max(l.x1, w.x1); l.y1 = std::max(l.y1, w.y1);
    } while (it->Next(tesseract::RIL_WORD));
    std::vector<Line> out;
    for (auto& l : lines) {
        if (l.words.empty()) continue;
        double sum = 0;
        for (size_t i = 0; i < l.words.size(); ++i) { l.text += (i ? " " : "") + l.words[i].text; sum += l.words[i].conf; }
        l.conf = sum / l.words.size();
        out.push_back(l);
    }
    return out;
}

struct Orientation { bool detected = false, applied = false; int degrees = 0; double confidence = 0; std::string script; };

Orientation detect_orientation(Pix* pix, const std::string& tessdata) {
    Orientation o;
    tesseract::TessBaseAPI osd;
    if (osd.Init(tessdata.c_str(), "osd", tesseract::OEM_DEFAULT) != 0) return o;  // osd data missing: simply no detection
    osd.SetPageSegMode(tesseract::PSM_OSD_ONLY);
    osd.SetImage(pix);
    int deg = 0; float conf = 0; const char* script = nullptr; float sconf = 0;
    if (osd.DetectOrientationScript(&deg, &conf, &script, &sconf)) {
        o.detected = true; o.degrees = deg; o.confidence = conf; if (script) o.script = script;
    }
    osd.End();
    return o;
}

std::string line_json(const Line& l, size_t idx, double min_conf, bool with_words) {
    char id[32]; std::snprintf(id, sizeof id, "l%04zu", idx + 1);
    std::string s = "{\"id\":\"" + std::string(id) + "\",\"text\":" + json_escape(l.text) + ",\"confidence\":" + jnum(l.conf, 1) + ",\"uncertain\":" +
                    jbool(l.conf < min_conf) + ",\"bbox\":[" + std::to_string(l.x0) + "," + std::to_string(l.y0) + "," + std::to_string(l.x1) + "," + std::to_string(l.y1) + "]";
    if (with_words) {
        s += ",\"words\":[";
        for (size_t i = 0; i < l.words.size(); ++i) {
            const Word& w = l.words[i];
            s += std::string(i ? "," : "") + "{\"text\":" + json_escape(w.text) + ",\"confidence\":" + jnum(w.conf, 1) + ",\"uncertain\":" + jbool(w.conf < min_conf) +
                 ",\"bbox\":[" + std::to_string(w.x0) + "," + std::to_string(w.y0) + "," + std::to_string(w.x1) + "," + std::to_string(w.y1) + "]}";
        }
        s += "]";
    }
    return s + "}";
}

struct Rect { std::string id; int x, y, w, h; };
std::vector<Rect> parse_regions(const Value& req, int W, int H) {
    std::vector<Rect> out;
    const Value* p = params_of(req); const Value* regs = p ? member(*p, "regions") : nullptr;
    if (!regs) return out;
    if (regs->type != Value::Type::Array || regs->arr.size() > 200) throw EngineError("invalid_params", "params.regions must be an array of at most 200 rectangles");
    auto num = [](const Value& o, const char* a, const char* b) { const Value* v = member(o, a); if (!v) v = member(o, b);
        return (v && v->type == Value::Type::Number) ? std::stod(v->str) : std::nan(""); };
    for (size_t i = 0; i < regs->arr.size(); ++i) {
        const Value& o = regs->arr[i];
        double x = num(o, "x", "x"), y = num(o, "y", "y"), w = num(o, "width", "w"), h = num(o, "height", "h");
        if (std::isnan(x) || std::isnan(y) || std::isnan(w) || std::isnan(h) || w < 1 || h < 1)
            throw EngineError("invalid_params", "Region " + std::to_string(i) + " needs numeric x, y, width, height");
        int x0 = std::max(0, int(x)), y0 = std::max(0, int(y)), x1 = std::min(W, int(x + w)), y1 = std::min(H, int(y + h));
        if (x1 - x0 < 1 || y1 - y0 < 1) throw EngineError("invalid_params", "Region " + std::to_string(i) + " lies outside the image");
        const Value* idv = member(o, "id");
        std::string id = (idv && idv->type == Value::Type::String) ? idv->str : "r" + std::to_string(i + 1);
        std::string clean; for (char c : id) clean += (std::isalnum(static_cast<unsigned char>(c)) || c == '-' || c == '_') ? c : '_';
        out.push_back({clean.substr(0, 40), x0, y0, x1 - x0, y1 - y0});
    }
    return out;
}

struct Common {
    std::string langs_spec, tessdata; std::vector<std::string> langs; int psm; double min_conf; int dpi; bool auto_orient;
};
Common common_params(const Value& req, const std::string& default_langs) {
    Common c;
    c.langs_spec = param_str(req, "languages", default_langs);
    c.langs = split_langs(c.langs_spec);
    c.psm = int(param_num(req, "psm", 3));
    if (c.psm < 0 || c.psm > 13 || c.psm == 0) throw EngineError("invalid_params", "psm must be between 1 and 13");
    c.min_conf = param_num(req, "min_confidence", 70);
    if (c.min_conf < 0 || c.min_conf > 100) throw EngineError("invalid_params", "min_confidence must be between 0 and 100");
    c.dpi = int(param_num(req, "dpi", 0));
    if (c.dpi != 0 && (c.dpi < 70 || c.dpi > 1200)) throw EngineError("invalid_params", "dpi must be between 70 and 1200");
    c.auto_orient = param_bool(req, "auto_orient", false);
    std::string joined; for (size_t i = 0; i < c.langs.size(); ++i) joined += (i ? "+" : "") + c.langs[i];
    c.langs_spec = joined;
    c.tessdata = find_tessdata(c.langs);
    return c;
}

struct Recognised { std::vector<Line> lines; Orientation orient; };
void init_api(tesseract::TessBaseAPI& api, const Common& c) {
    if (api.Init(c.tessdata.c_str(), c.langs_spec.c_str(), tesseract::OEM_LSTM_ONLY) != 0)
        throw EngineError("ocr_init_failed", "Tesseract could not initialise with the requested languages", false);
    api.SetPageSegMode(static_cast<tesseract::PageSegMode>(c.psm));
    api.SetVariable("debug_file", "/dev/null");
}

std::string label_for_regions(const std::vector<Rect>& r) { return r.empty() ? "page" : "regions"; }

Result recognize_text(const Value& req) {
    Common c = common_params(req, "ben+eng");
    Input in = load_pix(req);
    std::vector<Rect> regions = parse_regions(req, in.w, in.h);
    Orientation orient;
    if (c.auto_orient) {
        orient = detect_orientation(in.pix.get(), c.tessdata);
        if (orient.detected && orient.degrees != 0 && orient.confidence >= 2.0) {
            // Tesseract reports the clockwise rotation of the text; undo it. Region coordinates then refer to the rotated image.
            int quads = ((360 - orient.degrees) / 90) % 4;
            if (!regions.empty()) throw EngineError("invalid_params", "auto_orient cannot be combined with regions (coordinates would change)");
            in.pix.reset(pixRotateOrth(in.pix.release(), quads));
            in.w = int(pixGetWidth(in.pix.get())); in.h = int(pixGetHeight(in.pix.get()));
            orient.applied = true;
        }
    }
    tesseract::TessBaseAPI api;
    init_api(api, c);
    api.SetImage(in.pix.get());
    if (c.dpi) api.SetSourceResolution(c.dpi);
    std::vector<Line> all; std::string regions_json = "[";
    if (regions.empty()) all = read_lines(api, 0, 0);
    else {
        for (size_t i = 0; i < regions.size(); ++i) {
            const Rect& r = regions[i];
            api.SetRectangle(r.x, r.y, r.w, r.h);
            auto ls = read_lines(api, 0, 0);
            double sum = 0; std::string text;
            for (auto& l : ls) { sum += l.conf; text += (text.empty() ? "" : "\n") + l.text; }
            regions_json += std::string(i ? "," : "") + "{\"id\":" + json_escape(r.id) + ",\"bbox\":[" + std::to_string(r.x) + "," + std::to_string(r.y) + "," + std::to_string(r.x + r.w) + "," +
                            std::to_string(r.y + r.h) + "],\"text\":" + json_escape(text) + ",\"confidence\":" + jnum(ls.empty() ? 0 : sum / ls.size(), 1) + ",\"line_count\":" + std::to_string(ls.size()) + "}";
            all.insert(all.end(), ls.begin(), ls.end());
        }
    }
    regions_json += "]";
    api.End();

    size_t words = 0, uncertain_words = 0, uncertain_lines = 0; double wsum = 0; std::string text;
    for (auto& l : all) {
        text += (text.empty() ? "" : "\n") + l.text;
        if (l.conf < c.min_conf) ++uncertain_lines;
        for (auto& w : l.words) { ++words; wsum += w.conf; if (w.conf < c.min_conf) ++uncertain_words; }
    }
    bool with_words = words <= kInlineWordLimit;
    std::string lines = "[";
    for (size_t i = 0; i < all.size(); ++i) lines += (i ? "," : "") + line_json(all[i], i, c.min_conf, with_words);
    lines += "]";
    std::string pg; { const Value* p = params_of(req); const Value* v = p ? member(*p, "page_number") : nullptr; if (v && v->type == Value::Type::Number) pg = ",\"page_number\":" + v->str; }
    std::string d = "{\"language\":" + json_escape(c.langs_spec) + ",\"psm\":" + std::to_string(c.psm) + pg + ",\"image\":{\"path\":" + json_escape(in.rel) + ",\"width\":" + std::to_string(in.w) +
        ",\"height\":" + std::to_string(in.h) + "},\"scope\":" + json_escape(label_for_regions(regions)) + ",\"text\":" + json_escape(text) + ",\"line_count\":" + std::to_string(all.size()) +
        ",\"word_count\":" + std::to_string(words) + ",\"mean_confidence\":" + jnum(words ? wsum / words : 0, 1) + ",\"min_confidence_threshold\":" + jnum(c.min_conf, 1) +
        ",\"uncertain_lines\":" + std::to_string(uncertain_lines) + ",\"uncertain_words\":" + std::to_string(uncertain_words) + ",\"words_inline\":" + jbool(with_words) +
        ",\"lines\":" + lines + ",\"regions\":" + regions_json + ",\"orientation\":{\"detected\":" + jbool(orient.detected) + ",\"applied\":" + jbool(orient.applied) +
        ",\"degrees\":" + std::to_string(orient.degrees) + ",\"confidence\":" + jnum(orient.confidence, 2) + ",\"script\":" + json_escape(orient.script) + "}}";
    Result res; res.data = d;
    if (all.empty()) res.warnings.push_back("no text recognised");
    if (uncertain_words) res.warnings.push_back(std::to_string(uncertain_words) + " word(s) below the confidence threshold");
    // full result as a file reference (large pages stay out of the inline data)
    fs::path out = make_output_dir(req, kName) / "ocr.json";
    std::ofstream(out, std::ios::binary) << d;
    res.output_refs.push_back(file_ref_json("ocr-json", out, "application/json"));
    return res;
}

// ---- mathematics ----------------------------------------------------------------------------------
std::vector<uint32_t> codepoints(const std::string& s) {
    std::vector<uint32_t> out;
    for (size_t i = 0; i < s.size();) {
        unsigned char c = s[i]; uint32_t cp; int n;
        if (c < 0x80) { cp = c; n = 1; } else if ((c >> 5) == 6) { cp = c & 0x1F; n = 2; } else if ((c >> 4) == 14) { cp = c & 0x0F; n = 3; } else { cp = c & 0x07; n = 4; }
        for (int k = 1; k < n && i + k < s.size(); ++k) cp = (cp << 6) | (static_cast<unsigned char>(s[i + k]) & 0x3F);
        out.push_back(cp); i += n;
    }
    return out;
}
struct MathFacts { bool math_like = false, structural = false, odd_symbols = false; int operators = 0, digits = 0, letters = 0; };
MathFacts analyse_math(const std::string& text) {
    MathFacts f;
    static const std::set<uint32_t> ops = {'+', '-', '=', '*', '/', '^', '<', '>', 0xD7, 0xF7, 0xB1, 0x2212, 0x2260, 0x2264, 0x2265, 0x2248, 0x221E};
    static const std::set<uint32_t> structural = {0x222B, 0x2211, 0x220F, 0x221A, 0x2202, 0x2207, 0x23A7, 0x23A8, 0x23A9, 0x239B, 0x239D};
    static const std::set<uint32_t> trusted = {'(', ')', '[', ']', '{', '}', '.', ',', ':', ';', '|', '!', '%', 0xB2, 0xB3, 0x3C0, 0xB0};
    bool bar_only = true; size_t visible = 0;
    for (uint32_t cp : codepoints(text)) {
        if (cp == ' ' || cp == '\n' || cp == '\t') continue;
        ++visible;
        if (ops.count(cp)) ++f.operators;
        else if (cp >= '0' && cp <= '9') ++f.digits;
        else if (cp >= 0x9E6 && cp <= 0x9EF) ++f.digits;
        else if ((cp >= 'a' && cp <= 'z') || (cp >= 'A' && cp <= 'Z')) ++f.letters;
        else if (structural.count(cp)) f.structural = true;
        else if (!trusted.count(cp) && !(cp >= 0x980 && cp <= 0x9FF)) f.odd_symbols = true;
        if (cp != '-' && cp != '_' && cp != 0x2014 && cp != 0x2015 && cp != 0x2212) bar_only = false;
    }
    if (visible >= 3 && bar_only) f.structural = true;  // a lone fraction bar => stacked fraction layout
    f.math_like = f.structural || (f.operators >= 1 && (f.digits + f.letters) >= 1 && text.find('=') != std::string::npos) || (f.operators >= 2 && f.digits >= 1);
    return f;
}

Result recognize_math(const Value& req) {
    Common c = common_params(req, "eng");
    bool have_equ = false; for (auto& l : languages_in(c.tessdata)) if (l == "equ") have_equ = true;
    Input in = load_pix(req);
    std::vector<Rect> regions = parse_regions(req, in.w, in.h);
    bool whole = param_bool(req, "whole_image", false);
    if (whole) regions.assign(1, Rect{"whole", 0, 0, in.w, in.h});
    tesseract::TessBaseAPI api;
    init_api(api, c);
    api.SetImage(in.pix.get());
    if (c.dpi) api.SetSourceResolution(c.dpi);

    struct Expr { std::string id, text, status, reason; double conf; int x0, y0, x1, y1; bool flagged; };
    std::vector<Expr> exprs; size_t lines_seen = 0;
    auto classify = [&](const std::string& id, const std::string& text, double conf, int x0, int y0, int x1, int y1, int nlines) {
        MathFacts f = analyse_math(text);
        if (!f.math_like && !whole) return;
        Expr e{id, text, "", "", conf, x0, y0, x1, y1, true};
        if (f.structural) { e.status = "unsupported"; e.reason = "structural mathematics (fraction, root, sum or integral layout) cannot be read by this engine"; }
        else if (nlines >= 3) { e.status = "unsupported"; e.reason = "multi-line stacked layout (matrix, fraction or working) is not supported"; }
        else if (conf < 60 || f.odd_symbols) { e.status = "uncertain"; e.reason = f.odd_symbols ? "contains symbols this engine does not read reliably" : "low OCR confidence"; }
        else if (conf < c.min_conf + 10) { e.status = "uncertain"; e.reason = "confidence is below the verification threshold"; }
        else { e.status = "approximate"; e.reason = "linear text approximation; not verified (letters/digits and + - = may still be confused, e.g. 1/l, 0/O, x/times)"; e.flagged = false; }
        if (text.empty()) { e.status = "unsupported"; e.reason = "nothing recognised in this region"; }
        exprs.push_back(e);
    };
    if (regions.empty()) {
        for (auto& l : read_lines(api, 0, 0)) { ++lines_seen; char id[32]; std::snprintf(id, sizeof id, "m%04zu", exprs.size() + 1); classify(id, l.text, l.conf, l.x0, l.y0, l.x1, l.y1, 1); }
    } else {
        for (auto& r : regions) {
            api.SetRectangle(r.x, r.y, r.w, r.h);
            auto ls = read_lines(api, 0, 0);
            std::string text; double sum = 0; for (auto& l : ls) { text += (text.empty() ? "" : "\n") + l.text; sum += l.conf; ++lines_seen; }
            std::string t1 = text; std::replace(t1.begin(), t1.end(), '\n', ' ');
            classify(r.id, whole ? t1 : text, ls.empty() ? 0 : sum / ls.size(), r.x, r.y, r.x + r.w, r.y + r.h, int(ls.size()));
        }
    }
    api.End();

    Result res; std::string items = "["; size_t flagged = 0, approx = 0, uncertain = 0, unsupported = 0;
    fs::path crops = make_output_dir(req, kName) / "math";
    for (size_t i = 0; i < exprs.size(); ++i) {
        Expr& e = exprs[i];
        std::string ref_id;
        if (e.flagged) {  // preserve the source image of every uncertain/unsupported expression for later processing
            ++flagged; fs::create_directories(crops);
            std::string clean; for (char ch : e.id) clean += (std::isalnum(static_cast<unsigned char>(ch)) || ch == '-' || ch == '_') ? ch : '_';
            fs::path out = crops / (clean + ".png");
            int pad = 6, x0 = std::max(0, e.x0 - pad), y0 = std::max(0, e.y0 - pad), x1 = std::min(in.w, e.x1 + pad), y1 = std::min(in.h, e.y1 + pad);
            BOX* box = boxCreate(x0, y0, x1 - x0, y1 - y0);
            PixPtr crop(pixClipRectangle(in.pix.get(), box, nullptr));
            boxDestroy(&box);
            if (crop && pixWrite(out.c_str(), crop.get(), IFF_PNG) == 0) { ref_id = ("math-" + clean).substr(0, 64); res.output_refs.push_back(file_ref_json(ref_id, out, "image/png")); }
        }
        if (e.status == "approximate") ++approx; else if (e.status == "uncertain") ++uncertain; else ++unsupported;
        items += std::string(i ? "," : "") + "{\"id\":" + json_escape(e.id) + ",\"text\":" + json_escape(e.text) + ",\"latex\":null,\"status\":" + json_escape(e.status) +
                 ",\"reason\":" + json_escape(e.reason) + ",\"confidence\":" + jnum(e.conf, 1) + ",\"needs_review\":true,\"source\":{\"image\":" + json_escape(in.rel) + ",\"bbox\":[" +
                 std::to_string(e.x0) + "," + std::to_string(e.y0) + "," + std::to_string(e.x1) + "," + std::to_string(e.y1) + "]" +
                 (ref_id.empty() ? "" : ",\"crop_ref_id\":" + json_escape(ref_id)) + "}}";
    }
    items += "]";
    res.data = "{\"language\":" + json_escape(c.langs_spec) + ",\"capability\":\"text approximation only; no LaTeX, no structural math, never verified\",\"equation_model_installed\":" + jbool(have_equ) +
               ",\"image\":{\"path\":" + json_escape(in.rel) + ",\"width\":" + std::to_string(in.w) + ",\"height\":" + std::to_string(in.h) + "},\"lines_scanned\":" + std::to_string(lines_seen) +
               ",\"expressions\":" + items + ",\"summary\":{\"total\":" + std::to_string(exprs.size()) + ",\"approximate\":" + std::to_string(approx) + ",\"uncertain\":" +
               std::to_string(uncertain) + ",\"unsupported\":" + std::to_string(unsupported) + ",\"source_crops_preserved\":" + std::to_string(flagged) + "}}";
    res.warnings.push_back("mathematical recognition is approximate; every expression has needs_review=true");
    if (flagged) res.warnings.push_back(std::to_string(flagged) + " expression(s) uncertain or unsupported; source crops kept for later processing");
    return res;
}

}  // namespace

EngineInfo make_ocr_engine() {
    EngineInfo info{kName, kVersion, {"describe", "ping", "recognize_text", "recognize_math"}, {}, {}};
    info.handlers["recognize_text"] = recognize_text;
    info.handlers["recognize_math"] = recognize_math;
    return info;
}

}  // namespace hqm
