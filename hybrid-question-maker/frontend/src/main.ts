import { mount } from "./app";
import "./styles.css";

/** API address: /config.json (deploy-time, optional) > VITE_API_BASE_URL (build time) > local default. Public values only. */
async function loadConfig(): Promise<{ apiBaseUrl: string; mathClassUrl?: string }> {
  try {
    const r = await fetch("/config.json", { cache: "no-store" });
    if (r.ok) {
      const c = (await r.json()) as { apiBaseUrl?: string; mathClassUrl?: string };
      const math = typeof c.mathClassUrl === "string" && /^https?:\/\//.test(c.mathClassUrl) ? { mathClassUrl: c.mathClassUrl } : {};
      if (typeof c.apiBaseUrl === "string" && /^https?:\/\//.test(c.apiBaseUrl)) return { apiBaseUrl: c.apiBaseUrl, ...math };
    }
  } catch {
    /* no runtime config */
  }
  return { apiBaseUrl: import.meta.env.VITE_API_BASE_URL || "http://localhost:8080", ...(import.meta.env.VITE_MATH_CLASS_URL ? { mathClassUrl: import.meta.env.VITE_MATH_CLASS_URL as string } : {}) };
}

const root = document.getElementById("app");
if (root) void loadConfig().then((cfg) => mount(root, cfg));
