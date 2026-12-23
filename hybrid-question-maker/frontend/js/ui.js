// Tiny DOM helpers. Text is always set with textContent - never innerHTML - so data from the server can never inject markup.

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

export function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }

export function formatDuration(totalSeconds) {
  const s = Math.max(0, Math.floor(totalSeconds));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

export function formatKB(kb) { return !kb ? "-" : kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${kb} kB`; }

export function pill(text, tone) { return h("span", { class: `pill ${tone}` }, text); }

const ENGINE_TONE = { ready: "ok", degraded: "warn", starting: "warn", registered: "muted", stopped: "muted", unavailable: "bad" };
export const engineTone = (state) => ENGINE_TONE[state] ?? "muted";

/** <select> from [{value, label}] with a placeholder entry (value ""). */
export function select(options, value, onchange, { placeholder = "Choose…", disabled = false, label = "", id = "" } = {}) {
  const el = h("select", { class: "input", "aria-label": label || null, id: id || null, disabled, onchange: (e) => onchange(e.target.value) },
    h("option", { value: "" }, placeholder),
    options.map((o) => h("option", { value: o.value, selected: o.value === value }, o.label)));
  el.value = options.some((o) => o.value === value) ? value : "";
  return el;
}

// Text with $...$ (LaTeX) parts, rendered by the bundled KaTeX. Without KaTeX the plain text stays readable.
export function mathText(value) {
  const out = h("span", { class: "math" });
  String(value ?? "").split(/(\$\$[^$]+\$\$|\$[^$]+\$)/).forEach((part, i) => {
    if (!part) return;
    if (i % 2 && globalThis.katex) {
      const span = h("span");
      try {
        globalThis.katex.render(part.replace(/^\$+|\$+$/g, ""), span, { throwOnError: false, displayMode: false });
        return out.append(span);
      } catch { /* show the source */ }
    }
    out.append(document.createTextNode(part));
  });
  return out;
}

export const DIFFICULTY_NAMES = ["Very Easy", "Easy", "Basic", "Moderate", "Intermediate", "Upper Intermediate", "Hard", "Very Hard", "Expert", "Extreme"];

// Provider names and problem categories as a teacher or operator should read them (the engine reports plain tokens).
const PROVIDER_LABELS = { gemini: "Google Gemini", openai: "OpenAI", groq: "Groq" };
export const providerLabel = (name) => PROVIDER_LABELS[name] ?? (name ? String(name).charAt(0).toUpperCase() + String(name).slice(1) : "-");

const PROBLEM_LABELS = {
  rate_limited: "Rate limit reached", quota_exhausted: "Quota used up", auth_invalid: "API key rejected", auth_failed: "API key rejected",
  permission_denied: "Access denied (billing or permissions)", model_not_found: "Model not available", server_error: "Provider error", network: "Could not be reached",
  timeout: "Did not answer in time", bad_output: "Invalid answer", empty: "Empty answer", truncated: "Answer cut off", blocked: "Declined by the provider", bad_request: "Request refused",
};
export const problemLabel = (c) => PROBLEM_LABELS[c] ?? (c ? String(c).replace(/_/g, " ") : "-");

const AI_STATE = { ready: ["Ready", "ok"], rate_limited: ["Rate-limited", "warn"], auth_failure: ["Key rejected", "bad"], unavailable: ["Unavailable", "bad"],
  not_configured: ["Not configured", "muted"], configured: ["Configured", "muted"] };
export const aiState = (state) => AI_STATE[state] ?? [String(state ?? "-"), "muted"];
