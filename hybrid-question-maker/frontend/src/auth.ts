import type { ApiClient } from "./api/client";
import { ApiError } from "./api/client";
import type { SessionInfo } from "./api/types";

/** What Math Class puts after the # when it sends the teacher here: a signed 60-second token and the way back. */
export interface Launch {
  token: string;
  back: string | null;
}

/** "#launch=...&back=..." -> Launch. The fragment never reaches any server; only this script reads it. */
export function parseLaunchHash(hash: string): Launch | null {
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const token = params.get("launch");
  if (!token || token.length > 4096 || !/^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(token)) return null;
  return { token, back: safeBackUrl(params.get("back")) };
}

/** The "back to Math Class" link must be a plain https (or local http) page, never a script or data URL. */
export function safeBackUrl(value: string | null): string | null {
  if (!value || value.length > 500) return null;
  try {
    const u = new URL(value);
    if (u.username || u.password) return null;
    if (u.protocol === "https:" || (u.protocol === "http:" && ["localhost", "127.0.0.1"].includes(u.hostname))) return u.toString();
  } catch {
    /* not a URL */
  }
  return null;
}

export interface Session {
  token: string;
  expiresAt: number;
  teacherName: string;
  backUrl: string | null;
}

const STORE = "hqm.session";

export function loadSession(now = Date.now()): Session | null {
  try {
    const raw = sessionStorage.getItem(STORE);
    if (!raw) return null;
    const s = JSON.parse(raw) as Session;
    if (typeof s.token !== "string" || typeof s.expiresAt !== "number" || s.expiresAt <= now) return null;
    return { token: s.token, expiresAt: s.expiresAt, teacherName: String(s.teacherName ?? ""), backUrl: safeBackUrl(s.backUrl ?? null) };
  } catch {
    return null;
  }
}
export function saveSession(s: Session | null): void {
  try {
    if (s) sessionStorage.setItem(STORE, JSON.stringify(s));
    else sessionStorage.removeItem(STORE);
  } catch {
    /* storage unavailable: the session then lives in memory only */
  }
}

export type SignInResult = { ok: true; session: Session } | { ok: false; message: string };

/**
 * Called once at start-up. If the address carries a launch token it is removed from the address bar FIRST (so it cannot be
 * copied, bookmarked or shared) and exchanged for a session; otherwise a still-valid session from this tab is reused.
 */
export async function signIn(client: ApiClient, location: Location, history: History): Promise<SignInResult> {
  const launch = parseLaunchHash(location.hash);
  if (location.hash) history.replaceState(null, "", location.pathname + location.search);
  if (!launch) {
    const existing = loadSession();
    return existing ? { ok: true, session: existing } : { ok: false, message: "Open Hybrid Question Maker from the Teacher Dashboard in Math Class." };
  }
  try {
    const info: SessionInfo = await client.exchangeLaunchToken(launch.token);
    const session: Session = { token: info.session_token, expiresAt: Date.parse(info.expires_at), teacherName: info.teacher.name, backUrl: launch.back ?? loadSession()?.backUrl ?? null };
    saveSession(session);
    return { ok: true, session };
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) return { ok: false, message: "This sign-in link has expired or was already used. Open Hybrid Question Maker again from Math Class." };
    return { ok: false, message: e instanceof ApiError ? e.message : "Could not sign in." };
  }
}
