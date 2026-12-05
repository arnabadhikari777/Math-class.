import { mount } from "./app";
import "./styles.css";

/** API address: /config.json (deploy-time, optional) > VITE_API_BASE_URL (build time) > local default. Public values only. */
async function loadConfig(): Promise<{ apiBaseUrl: string }> {
  try {
    const r = await fetch("/config.json", { cache: "no-store" });
    if (r.ok) {
      const c = (await r.json()) as { apiBaseUrl?: string };
      if (typeof c.apiBaseUrl === "string" && /^https?:\/\//.test(c.apiBaseUrl)) return { apiBaseUrl: c.apiBaseUrl };
    }
  } catch {
    /* no runtime config */
  }
  return { apiBaseUrl: import.meta.env.VITE_API_BASE_URL || "http://localhost:8080" };
}

const root = document.getElementById("app");
if (root) void loadConfig().then((cfg) => mount(root, cfg));
