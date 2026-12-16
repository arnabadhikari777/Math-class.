// Application shell: sign-in, connection status, navigation and the Phase 2 teacher screens
// (create questions, question sets and tests, question search, categories) plus the read-only system overview.
// There is no file upload, no OCR and no prompt box anywhere: the teacher only selects options.

import { ApiClient, ApiError } from "./api.js";
import { signIn, saveSession, loadSession } from "./auth.js";
import { h, clear, formatDuration, formatKB, pill, engineTone, providerLabel, problemLabel, aiState } from "./ui.js";
import { createGenerateView } from "./generate.js";
import { createSetsView } from "./sets.js";
import { createSearchView } from "./search.js";
import { createCategoriesView } from "./categories.js";
import { formatIST } from "./time.js";

const VIEWS = [["generate", "Create questions"], ["sets", "Question sets"], ["search", "Find questions"], ["categories", "Categories"], ["system", "System"]];
const FACTORIES = { generate: createGenerateView, sets: createSetsView, search: createSearchView, categories: createCategoriesView };

const POLL_MS = 15000;
const REFRESH_WHEN_LEFT_MS = 15 * 60 * 1000;

/**
 * @param {HTMLElement} root
 * @param {{apiBaseUrl: string, mathClassUrl: string|null}} cfg
 * @param {object} env injectable browser pieces (for tests)
 */
export function mount(root, cfg, env = {}) {
  const loc = env.location ?? globalThis.location;
  const hist = env.history ?? globalThis.history;
  const storage = env.storage ?? globalThis.sessionStorage;
  const pollMs = env.pollMs ?? POLL_MS;

  const app = {
    state: "loading",      // loading | needs_login | unreachable | expired | dashboard
    message: "",
    session: null,
    status: null,          // last /system/status payload
    connection: "connecting", // connecting | connected | offline
    lastUpdated: null,
    pendingLaunch: null,
    busyEngine: null,
    timer: null,
    view: "generate",      // generate | sets | search | categories | system
    views: {},             // created once and kept, so a half-filled form survives the 15-second status refresh
  };
  const client = new ApiClient(cfg.apiBaseUrl, { getToken: () => app.session?.token ?? null, fetchFn: env.fetchFn, timeoutMs: env.timeoutMs });

  function set(patch) { Object.assign(app, patch); render(); }

  const viewCtx = { client, env, openSet: (id) => { go("sets"); app.views.sets?.open(id); } };
  function getView(name) { return (app.views[name] ??= FACTORIES[name](viewCtx)); }
  function destroyViews() { for (const v of Object.values(app.views)) v.destroy?.(); app.views = {}; }
  function go(name) {
    if (!VIEWS.some(([n]) => n === name)) name = "generate";
    app.view = name;
    try { hist.replaceState(null, "", `#/${name}`); } catch { /* not important */ }
    render();
    if (name !== "system") app.views[name]?.refresh?.();
  }
  const fromHash = () => { const m = /^#\/([a-z]+)/.exec(loc.hash || ""); return m && VIEWS.some(([n]) => n === m[1]) ? m[1] : "generate"; };

  async function start() {
    set({ state: "loading", connection: "connecting", message: "" });
    const r = await signIn(client, loc, hist, storage, app.pendingLaunch);
    app.pendingLaunch = null;
    if (!r.ok) {
      if (r.unreachable) return set({ state: "unreachable", connection: "offline", message: r.message, pendingLaunch: r.launch ?? null });
      return set({ state: "needs_login", connection: "offline", message: r.message });
    }
    app.session = r.session;
    app.view = fromHash();
    await refresh();
    app.timer = setInterval(refresh, pollMs);
  }

  async function refresh() {
    if (!app.session) return;
    try {
      if (app.session.expiresAt - Date.now() < REFRESH_WHEN_LEFT_MS) await renewSession();
      const status = await client.systemStatus();
      set({ state: "dashboard", status, connection: "connected", lastUpdated: new Date(), message: "" });
    } catch (e) {
      handleError(e);
    }
  }

  async function renewSession() {
    try {
      const info = await client.refreshSession();
      app.session = { ...app.session, token: info.session_token, expiresAt: Date.parse(info.expires_at) };
      saveSession(app.session, storage);
    } catch (e) {
      if (!(e instanceof ApiError) || e.status === 401) throw e; // a failed refresh for other reasons is retried next time
    }
  }

  function handleError(e) {
    if (e instanceof ApiError && e.status === 401) return expire();
    if (e instanceof ApiError && e.unreachable) {
      // keep showing the last known data, but say clearly that it is stale
      return set({ connection: "offline", message: e.message, state: app.status ? "dashboard" : "unreachable" });
    }
    set({ connection: "offline", message: e instanceof ApiError ? e.message : "Unexpected error.", state: app.status ? "dashboard" : "unreachable" });
  }

  function expire() {
    stopTimer(); destroyViews();
    saveSession(null, storage);
    set({ session: null, status: null, state: "expired", connection: "offline", message: "Your session has ended. Open Hybrid Question Maker again from Math Class." });
  }

  function signOut() {
    stopTimer(); destroyViews();
    saveSession(null, storage);
    set({ session: null, status: null, state: "needs_login", connection: "offline", message: "You have signed out." });
  }

  function stopTimer() { if (app.timer) { clearInterval(app.timer); app.timer = null; } }

  async function checkEngine(name) {
    set({ busyEngine: name });
    try { await client.checkEngine(name); await refresh(); } catch (e) { handleError(e); } finally { set({ busyEngine: null }); }
  }

  // ---- rendering ------------------------------------------------------------------------------------------

  const mathUrl = () => app.session?.backUrl ?? cfg.mathClassUrl;

  function header() {
    const tone = { connected: "ok", connecting: "warn", offline: "bad" }[app.connection];
    const label = { connected: "Connected", connecting: "Connecting…", offline: "Backend unreachable" }[app.connection];
    return h("header", { class: "topbar" },
      h("div", { class: "brand" }, h("img", { src: "assets/logo.svg", alt: "", width: 28, height: 28 }), h("div", {}, h("strong", {}, "Hybrid Question Maker"), h("span", { class: "sub" }, "2.0 · Phase 2"))),
      h("div", { class: "topbar-right" },
        h("span", { class: `conn ${tone}`, "data-role": "connection", role: "status", "aria-live": "polite" }, h("i", { class: "dot", "aria-hidden": "true" }), label),
        app.session ? h("span", { class: "who", "data-role": "teacher" }, app.session.teacherName) : null,
        mathUrl() ? h("a", { class: "btn ghost", href: mathUrl(), "data-role": "back" }, "Back to Math Class") : null,
        app.session ? h("button", { class: "btn ghost", type: "button", onclick: signOut, "data-role": "signout" }, "Sign out") : null));
  }

  function notice(title, text, ...actions) {
    return h("section", { class: "notice", role: "alert", "data-role": "notice" }, h("h2", {}, title), h("p", {}, text), h("div", { class: "actions" }, ...actions));
  }

  function card(title, ...body) { return h("section", { class: "card" }, h("h2", {}, title), ...body); }
  function kv(rows) {
    return h("dl", { class: "kv" }, rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));
  }

  // Every AI provider (Gemini, OpenAI, Groq): configuration from the server settings plus what the engine observed while running.
  // Older backends only send the Gemini block, so that card is still shown for them.
  function aiCard(s, g) {
    const ai = s.ai;
    if (!ai) {
      return card("Gemini", kv([["Settings loaded", g.configured ? "Yes" : "No key configured"], ["API keys", String(g.key_count ?? 0)], ["Default model", g.default_model || "-"], ["Requests sent", String(g.requests_made ?? 0)]]),
        h("p", { class: "muted" }, g.note ?? ""));
    }
    const live = new Map(((ai.runtime && ai.runtime.providers) || []).map((p) => [p.provider, p]));
    const order = ai.configured_order || [];
    return h("section", { class: "card wide", "data-role": "ai-providers" }, h("h2", {}, "AI providers"),
      kv([["Default provider", providerLabel(ai.default_provider)],
        ["If it cannot answer", ai.fallback_enabled ? (order.length > 1 ? `Switch to: ${order.slice(1).map(providerLabel).join(" → ")}` : "Switch to another provider (none other has a key)") : "Never switch provider (fallback is off)"]]),
      h("div", { class: "table-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["Provider", "State", "API keys", "Model", "Last success", "Last problem"].map((c) => h("th", { scope: "col" }, c)))),
        h("tbody", {}, (ai.providers || []).map((p) => {
          const r = live.get(p.provider) || {};
          const [label, tone] = aiState(r.state ?? (p.configured ? "configured" : "not_configured"));
          const usable = r.key_slots ? `${r.key_slots.usable} of ${r.key_slots.slots} usable` : String(p.key_count ?? 0);
          return h("tr", { "data-provider": p.provider },
            h("th", { scope: "row" }, providerLabel(p.provider), p.is_default ? h("span", { class: "sub block" }, "default") : null),
            h("td", {}, pill(label, tone), r.rate_limited_for_s ? h("span", { class: "sub block" }, `retry in about ${r.rate_limited_for_s} s`) : null),
            h("td", {}, usable), h("td", {}, r.model || p.model || "built-in default"),
            h("td", {}, r.last_success_at ? formatIST(r.last_success_at) : "-"), h("td", {}, r.last_error_category ? problemLabel(r.last_error_category) : "-"));
        })))),
      h("p", { class: "muted" }, ai.runtime_available ? "Status is read from the question-writing engine; checking it never sends a request to a provider. API keys are never shown."
        : "Live status appears after the first engine health check. API keys are never shown."));
  }

  function dashboard() {
    const s = app.status;
    const db = s.database ?? {};
    const inv = db.inventory;
    const g = s.gemini ?? {};
    const banner = app.connection === "offline"
      ? h("p", { class: "banner bad", role: "alert", "data-role": "stale" }, `${app.message || "The server cannot be reached."} Showing the last data received${app.lastUpdated ? ` at ${app.lastUpdated.toLocaleTimeString()}` : ""}.`)
      : null;
    return h("main", { class: "grid", "data-role": "dashboard" }, banner,
      card("System", kv([["Version", s.version], ["Environment", s.environment], ["Uptime", formatDuration(s.uptime_s)], ["API", `${s.api_version} · phase ${s.phase}`],
        ["Resources", `${s.resources?.goroutines ?? "-"} goroutines · engines use ${formatKB(s.resources?.engines_rss_kb_total)}`]])),
      card("Database", kv([["Mode", db.mode === "mongodb" ? "MongoDB Atlas" : "In-memory (development)"], ["Name", db.name ?? "-"], ["Initialisation", db.init ?? "-"],
        ["Collections", inv ? String(inv.collections.length) : "-"]]),
        inv ? h("ul", { class: "chips", "data-role": "collections" }, inv.collections.map((c) => h("li", { title: `${c.indexes.length} index(es)` }, `${c.name} · ${c.documents}`))) : null),
      aiCard(s, g),
      card("Single sign-in", kv([["Math Class SSO", s.sso?.configured ? "Configured" : "Not configured"], ["Issuer", s.sso?.issuer ?? "-"], ["Audience", s.sso?.audience ?? "-"]])),
      h("section", { class: "card wide", "data-role": "engines" }, h("h2", {}, "Engines"),
        h("p", { class: "muted" }, "Every engine is started, checked and instructed only by the Go orchestrator."),
        h("div", { class: "table-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, ["Engine", "Language", "Role", "State", "Memory", "Latency", ""].map((c) => h("th", { scope: "col" }, c)))),
          h("tbody", {}, (s.engines ?? []).map((e) => h("tr", { "data-engine": e.name },
            h("th", { scope: "row" }, e.name, h("span", { class: "sub block" }, `v${e.version}`)), h("td", {}, e.language), h("td", {}, e.kind),
            h("td", {}, pill(e.state, engineTone(e.state)), e.last_error ? h("span", { class: "sub block" }, e.last_error) : null),
            h("td", {}, formatKB(e.rss_kb)), h("td", {}, e.health ? `${e.health.latency_ms.toFixed(1)} ms` : "-"),
            h("td", {}, h("button", { class: "btn small", type: "button", disabled: app.busyEngine === e.name, onclick: () => checkEngine(e.name) }, app.busyEngine === e.name ? "Checking…" : "Check health"))))))),
        (s.engine_problems ?? []).length ? h("p", { class: "banner bad" }, `${s.engine_problems.length} engine manifest(s) could not be registered.`) : null),
      card("Time zone", h("p", {}, "All dates and times in this application are shown in Indian Standard Time (IST, UTC+05:30)."),
        h("p", { class: "muted", "data-role": "now-ist" }, `Now: ${formatIST(new Date())}`),
        (s.warnings ?? []).length ? h("ul", { class: "warnings" }, s.warnings.map((w) => h("li", {}, w))) : null));
  }

  function nav() {
    return h("nav", { class: "tabs", "aria-label": "Sections", "data-role": "nav" }, VIEWS.map(([name, label]) => h("button", { class: `tab${app.view === name ? " on" : ""}`, type: "button", "data-view": name, "aria-current": app.view === name ? "page" : null, onclick: () => go(name) }, label)));
  }

  function workspace() {
    const offline = app.connection === "offline" && app.view !== "system"
      ? h("p", { class: "banner bad", role: "alert", "data-role": "stale" }, `${app.message || "The server cannot be reached."} What you see may be out of date.`) : null;
    return h("div", { class: "workspace" }, nav(), offline, app.view === "system" ? dashboard() : getView(app.view).el);
  }

  function render() {
    clear(root);
    const view = h("div", { class: "shell" }, header());
    switch (app.state) {
      case "loading": view.append(h("main", { class: "center", "data-role": "loading", "aria-busy": "true" }, h("div", { class: "spinner", "aria-hidden": "true" }), h("p", {}, "Connecting to the server…"))); break;
      case "needs_login": view.append(notice("Sign in through Math Class", app.message, mathUrl() ? h("a", { class: "btn primary", href: `${mathUrl()}/teacher/hybrid/launch`, "data-role": "open-math" }, "Open from Math Class") : null)); break;
      case "expired": view.append(notice("Session ended", app.message, mathUrl() ? h("a", { class: "btn primary", href: `${mathUrl()}/teacher/hybrid/launch`, "data-role": "open-math" }, "Open from Math Class") : null)); break;
      case "unreachable": view.append(notice("Cannot reach the server", `${app.message} The server may be starting up (free hosting can take about a minute).`, h("button", { class: "btn primary", type: "button", onclick: start, "data-role": "retry" }, "Try again"))); break;
      default: view.append(workspace());
    }
    root.append(view);
  }

  render();
  void start();
  return { app, client, refresh, stop: stopTimer, signOut };
}
