// Shared helpers for C++ engines: work-directory path safety, SHA-256, file refs, tiny JSON writer.
// Header-only, C++17, standard library only. Intentionally duplicated per engine (like engine_protocol.hpp).
#pragma once

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#include "engine_protocol.hpp"

namespace hqm {
namespace fs = std::filesystem;

// ---- SHA-256 -------------------------------------------------------------------------------
inline std::string sha256_file(const fs::path& path) {
    static const uint32_t K[64] = {
        0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,
        0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
        0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,
        0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
        0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,
        0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};
    uint32_t h[8] = {0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
    auto rotr = [](uint32_t x, int n) { return (x >> n) | (x << (32 - n)); };
    auto block = [&](const unsigned char* p) {
        uint32_t w[64];
        for (int i = 0; i < 16; ++i) w[i] = (uint32_t(p[i*4]) << 24) | (uint32_t(p[i*4+1]) << 16) | (uint32_t(p[i*4+2]) << 8) | p[i*4+3];
        for (int i = 16; i < 64; ++i) {
            uint32_t s0 = rotr(w[i-15],7) ^ rotr(w[i-15],18) ^ (w[i-15] >> 3), s1 = rotr(w[i-2],17) ^ rotr(w[i-2],19) ^ (w[i-2] >> 10);
            w[i] = w[i-16] + s0 + w[i-7] + s1;
        }
        uint32_t a=h[0],b=h[1],c=h[2],d=h[3],e=h[4],f=h[5],g=h[6],hh=h[7];
        for (int i = 0; i < 64; ++i) {
            uint32_t t1 = hh + (rotr(e,6)^rotr(e,11)^rotr(e,25)) + ((e&f)^(~e&g)) + K[i] + w[i];
            uint32_t t2 = (rotr(a,2)^rotr(a,13)^rotr(a,22)) + ((a&b)^(a&c)^(b&c));
            hh=g; g=f; f=e; e=d+t1; d=c; c=b; b=a; a=t1+t2;
        }
        h[0]+=a; h[1]+=b; h[2]+=c; h[3]+=d; h[4]+=e; h[5]+=f; h[6]+=g; h[7]+=hh;
    };
    std::ifstream in(path, std::ios::binary);
    std::vector<unsigned char> buf(1 << 16), tail;
    uint64_t total = 0;
    while (in) {
        in.read(reinterpret_cast<char*>(buf.data()), std::streamsize(buf.size()));
        size_t n = size_t(in.gcount());
        total += n;
        tail.insert(tail.end(), buf.begin(), buf.begin() + std::ptrdiff_t(n));
        size_t off = 0;
        for (; off + 64 <= tail.size(); off += 64) block(tail.data() + off);
        tail.erase(tail.begin(), tail.begin() + std::ptrdiff_t(off));
    }
    tail.push_back(0x80);
    while (tail.size() % 64 != 56) tail.push_back(0);
    uint64_t bits = total * 8;
    for (int i = 7; i >= 0; --i) tail.push_back((unsigned char)(bits >> (i * 8)));
    for (size_t off = 0; off < tail.size(); off += 64) block(tail.data() + off);
    char out[65];
    for (int i = 0; i < 8; ++i) std::snprintf(out + i * 8, 9, "%08x", h[i]);
    return std::string(out, 64);
}

// ---- work directory ---------------------------------------------------------------------------
inline fs::path work_dir() {
    const char* raw = std::getenv("HYBRID_WORK_DIR");
    if (!raw || !*raw) throw EngineError("invalid_request", "HYBRID_WORK_DIR is not set for this engine process");
    return fs::weakly_canonical(fs::path(raw));
}
inline bool inside(const fs::path& root, const fs::path& p) {
    auto r = root.lexically_normal().string(), s = p.lexically_normal().string();
    if (!r.empty() && r.back() != '/') r += '/';
    return s.compare(0, r.size(), r) == 0;
}
// Resolve a work-dir-relative path; refuses absolute paths, traversal and symlink escapes.
inline fs::path resolve_path(const std::string& rel, bool must_exist) {
    if (rel.empty() || rel.find('\0') != std::string::npos || rel[0] == '/' || rel[0] == '\\')
        throw EngineError("path_outside_workdir", "File path must be relative to the work directory");
    fs::path root = work_dir(), target = fs::weakly_canonical(root / rel);
    if (!inside(root, target)) throw EngineError("path_outside_workdir", "File path escapes the work directory");
    if (must_exist && !fs::is_regular_file(target)) throw EngineError("file_not_found", "Input file does not exist", false, "{\"path\":" + json_escape(rel) + "}");
    return target;
}
inline fs::path make_output_dir(const Value& req, const std::string& engine) {
    std::string rel = param_str(req, "output_dir");
    const Value* jid = member(req, "job_id");
    if (rel.empty()) rel = "jobs/" + (jid ? jid->str : std::string("unknown")) + "/" + engine;
    fs::path p = resolve_path(rel, false);
    fs::create_directories(p);
    return p;
}

// ---- JSON writing ----------------------------------------------------------------------------
inline std::string jnum(double v, int prec = 3) {
    char b[48]; std::snprintf(b, sizeof b, "%.*f", prec, v);
    std::string s = b;
    if (s.find('.') != std::string::npos) { while (s.back() == '0') s.pop_back(); if (s.back() == '.') s.pop_back(); }
    return s == "-0" ? "0" : s;
}
inline std::string jbool(bool b) { return b ? "true" : "false"; }
inline std::string file_ref_json(const std::string& id, const fs::path& path, const std::string& media_type) {
    std::string rel = fs::relative(path, work_dir()).generic_string();
    return "{\"id\":" + json_escape(id.substr(0, 64)) + ",\"kind\":\"file\",\"path\":" + json_escape(rel) + ",\"media_type\":" +
           json_escape(media_type) + ",\"sha256\":\"" + sha256_file(path) + "\",\"size_bytes\":" + std::to_string(fs::file_size(path)) + "}";
}

}  // namespace hqm
