// Centralised runtime configuration. Public values only - never a secret.
//
// Order: /config.json (written at deploy time by scripts/build.mjs from the Render environment) > local development default.
// Every other module takes the API address from here; nothing else hard-codes a URL.

export const DEFAULT_API = "http://localhost:8080";

const isHttpUrl = (v) => typeof v === "string" && /^https?:\/\/[^\s/]+/.test(v);
const trimSlash = (v) => v.replace(/\/+$/, "");

/** @returns {Promise<{apiBaseUrl: string, mathClassUrl: string|null, source: string}>} */
export async function loadConfig(fetchFn = globalThis.fetch, base = "") {
  try {
    const r = await fetchFn(`${base}/config.json`, { cache: "no-store" });
    if (r.ok) {
      const c = await r.json();
      if (isHttpUrl(c.apiBaseUrl)) {
        return { apiBaseUrl: trimSlash(c.apiBaseUrl), mathClassUrl: isHttpUrl(c.mathClassUrl) ? trimSlash(c.mathClassUrl) : null, source: "config.json" };
      }
    }
  } catch {
    /* no runtime config: fall through to the development default */
  }
  return { apiBaseUrl: DEFAULT_API, mathClassUrl: null, source: "default" };
}
