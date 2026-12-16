// Build = validate + copy to dist/ + write dist/config.json from the environment. No dependencies, no bundler:
// the browser loads the ES modules directly. Run: node scripts/build.mjs
//
// Environment (public values only):
//   VITE_API_BASE_URL    origin of the Go backend service, e.g. https://hybrid-question-maker-api.onrender.com (required in production)
//   VITE_MATH_CLASS_URL  origin of the Math Class site (enables the "Back to Math Class" fallback link)
// (The VITE_ prefix is historical: these are the names already set in the Render dashboard, kept so nothing has to be re-entered.
//  There is no Vite any more.)
import { cpSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const dist = join(root, "dist");
const fail = (m) => { console.error(`build failed: ${m}`); process.exit(1); };

const walk = (dir) => readdirSync(dir).flatMap((n) => { const p = join(dir, n); return statSync(p).isDirectory() ? walk(p) : [p]; });

// 1. every script must parse
const scripts = walk(join(root, "js")).filter((f) => f.endsWith(".js"));
for (const f of scripts) {
  const r = spawnSync(process.execPath, ["--check", f], { encoding: "utf8" });
  if (r.status !== 0) fail(`${relative(root, f)} has a syntax error:\n${r.stderr}`);
}
// 2. index.html must reference files that exist, and no forbidden constructs may be present
const html = readFileSync(join(root, "index.html"), "utf8");
for (const m of html.matchAll(/(?:src|href)="((?!https?:|#)[^"]+)"/g)) {
  try { statSync(join(root, m[1])); } catch { fail(`index.html references a missing file: ${m[1]}`); }
}
if (/type\s*=\s*["']file["']/i.test(html) || scripts.some((f) => /FormData|type\s*=\s*["']file["']/.test(readFileSync(f, "utf8")))) fail("file upload controls are not part of this application (no upload workflow)");

// 3. assemble dist/
rmSync(dist, { recursive: true, force: true });
mkdirSync(dist, { recursive: true });
for (const item of ["index.html", "css", "js", "assets"]) cpSync(join(root, item), join(dist, item), { recursive: true });

const api = (process.env.VITE_API_BASE_URL || "").trim().replace(/\/+$/, "");
const math = (process.env.VITE_MATH_CLASS_URL || "").trim().replace(/\/+$/, "");
const ok = (v) => /^https?:\/\/[^\s/]+$/.test(v);
if (api && !ok(api)) fail("VITE_API_BASE_URL must look like https://host (no path)");
if (math && !ok(math)) fail("VITE_MATH_CLASS_URL must look like https://host (no path)");
if (process.env.NODE_ENV === "production" && !api) fail("VITE_API_BASE_URL is required for a production build");
const cfg = { apiBaseUrl: api || "http://localhost:8080", ...(math ? { mathClassUrl: math } : {}) };
writeFileSync(join(dist, "config.json"), JSON.stringify(cfg, null, 2) + "\n");
console.log(`frontend built: ${walk(dist).length} files in dist/ (apiBaseUrl=${cfg.apiBaseUrl})`);
