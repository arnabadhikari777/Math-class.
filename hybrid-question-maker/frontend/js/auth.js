// Sign-in with the Math Class teacher session. Math Class sends the teacher here with
//   <frontend>/#launch=<signed 60-second single-use token>&back=<url of the Math Class page>
// The fragment never reaches any server. It is removed from the address bar BEFORE anything else happens, exchanged once for
// a session token, and the session is kept for this browser tab only (sessionStorage).

import { ApiError } from "./api.js";

const STORE = "hqm.session";
const TOKEN_SHAPE = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;

/** "#launch=...&back=..." -> {token, back} or null. */
export function parseLaunchHash(hash) {
  const params = new URLSearchParams(String(hash || "").replace(/^#/, ""));
  const token = params.get("launch");
  if (!token || token.length > 4096 || !TOKEN_SHAPE.test(token)) return null;
  return { token, back: safeBackUrl(params.get("back")) };
}

/** The "back to Math Class" link must be a plain https (or local http) page - never a script: or data: URL. */
export function safeBackUrl(value) {
  if (!value || value.length > 500) return null;
  try {
    const u = new URL(value);
    if (u.username || u.password) return null;
    if (u.protocol === "https:" || (u.protocol === "http:" && ["localhost", "127.0.0.1"].includes(u.hostname))) return u.toString();
  } catch { /* not a URL */ }
  return null;
}

export function loadSession(storage = globalThis.sessionStorage, now = Date.now()) {
  try {
    const raw = storage.getItem(STORE);
    if (!raw) return null;
    const s = JSON.parse(raw);
    if (typeof s.token !== "string" || typeof s.expiresAt !== "number" || s.expiresAt <= now) return null;
    return { token: s.token, expiresAt: s.expiresAt, teacherName: String(s.teacherName ?? ""), backUrl: safeBackUrl(s.backUrl ?? null) };
  } catch {
    return null;
  }
}

export function saveSession(session, storage = globalThis.sessionStorage) {
  try {
    if (session) storage.setItem(STORE, JSON.stringify(session));
    else storage.removeItem(STORE);
  } catch { /* storage unavailable: the session then lives in memory only */ }
}

/**
 * Called once at start-up (and again by "Try again" with the launch token that could not be delivered).
 * @param pending a launch ({token, back}) kept in memory after a network failure; the token was never used, so it can be retried
 * @returns {Promise<{ok: true, session: object} | {ok: false, reason: "no_session"|"expired_link"|"error", message: string, unreachable?: boolean, launch?: object}>}
 */
export async function signIn(client, location, history, storage = globalThis.sessionStorage, pending = null) {
  const launch = pending ?? parseLaunchHash(location.hash);
  if (location.hash) history.replaceState(null, "", location.pathname + location.search); // token leaves the address bar first
  if (!launch) {
    const existing = loadSession(storage);
    return existing
      ? { ok: true, session: existing }
      : { ok: false, reason: "no_session", message: "Open Hybrid Question Maker from the Teacher Dashboard in Math Class." };
  }
  try {
    const info = await client.exchangeLaunchToken(launch.token);
    const session = { token: info.session_token, expiresAt: Date.parse(info.expires_at), teacherName: info.teacher.name,
      backUrl: launch.back ?? loadSession(storage)?.backUrl ?? null };
    saveSession(session, storage);
    return { ok: true, session };
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) {
      return { ok: false, reason: "expired_link", message: "This sign-in link has expired or was already used. Open Hybrid Question Maker again from Math Class." };
    }
    if (e instanceof ApiError && e.unreachable) return { ok: false, reason: "error", message: e.message, unreachable: true, launch };
    return { ok: false, reason: "error", message: e instanceof ApiError ? e.message : "Could not sign in." };
  }
}
