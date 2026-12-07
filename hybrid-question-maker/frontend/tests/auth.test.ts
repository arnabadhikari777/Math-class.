// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiClient, ApiError } from "../src/api/client";
import { loadSession, parseLaunchHash, safeBackUrl, saveSession, signIn } from "../src/auth";
import { friendlyError, mathClassBase } from "../src/app";

const TOKEN = "aaaa.bbbb.cccc";

describe("launch hash", () => {
  it("reads the token and the way back from the fragment", () => {
    const l = parseLaunchHash(`#launch=${TOKEN}&back=${encodeURIComponent("https://math.example.test/teacher/hybrid/bank")}`);
    expect(l).toEqual({ token: TOKEN, back: "https://math.example.test/teacher/hybrid/bank" });
  });
  it("rejects anything that is not a compact token", () => {
    for (const h of ["", "#", "#launch=", "#launch=abc", "#launch=a.b", "#launch=a.b.c.d", "#launch=<script>.b.c", `#launch=${"a".repeat(5000)}.b.c`]) expect(parseLaunchHash(h)).toBeNull();
  });
  it("accepts only plain https (or local http) return addresses", () => {
    expect(safeBackUrl("https://math.example.test/x")).toBe("https://math.example.test/x");
    expect(safeBackUrl("http://localhost:5000/x")).toBe("http://localhost:5000/x");
    for (const bad of [null, "", "javascript:alert(1)", "data:text/html,x", "http://evil.test/", "https://user:pw@evil.test/", "//evil.test", "x".repeat(600)]) expect(safeBackUrl(bad)).toBeNull();
  });
});

describe("sign-in", () => {
  beforeEach(() => sessionStorage.clear());
  const fakeEnv = (hash: string) => {
    const location = { hash, pathname: "/", search: "" } as unknown as Location;
    const history = { replaceState: vi.fn() } as unknown as History;
    return { location, history };
  };
  const clientReturning = (fn: () => Promise<unknown>) => ({ exchangeLaunchToken: fn }) as unknown as ApiClient;

  it("removes the token from the address bar first, then trades it for a session", async () => {
    const { location, history } = fakeEnv(`#launch=${TOKEN}&back=${encodeURIComponent("https://math.example.test/teacher/hybrid/bank")}`);
    const exchange = vi.fn().mockResolvedValue({ session_token: "sess", expires_at: new Date(Date.now() + 3600_000).toISOString(), teacher: { id: "teacher", name: "Sir" } });
    const r = await signIn(clientReturning(exchange), location, history);
    expect(history.replaceState).toHaveBeenCalledWith(null, "", "/");
    expect(exchange).toHaveBeenCalledWith(TOKEN);
    expect(r.ok && r.session.token).toBe("sess");
    expect(r.ok && r.session.backUrl).toBe("https://math.example.test/teacher/hybrid/bank");
    expect(loadSession()?.token).toBe("sess");
  });
  it("tells the teacher what to do when the link expired or was used", async () => {
    const { location, history } = fakeEnv(`#launch=${TOKEN}`);
    const r = await signIn(clientReturning(() => Promise.reject(new ApiError(401, "invalid_token", "x"))), location, history);
    expect(r.ok).toBe(false);
    expect(!r.ok && r.message).toMatch(/expired or was already used/);
    expect(loadSession()).toBeNull();
  });
  it("reuses a still-valid session of this tab and ignores an expired one", async () => {
    saveSession({ token: "old", expiresAt: Date.now() + 60_000, teacherName: "Sir", backUrl: null });
    const { location, history } = fakeEnv("");
    expect((await signIn(clientReturning(() => Promise.reject(new Error("no"))), location, history)).ok).toBe(true);
    saveSession({ token: "old", expiresAt: Date.now() - 1, teacherName: "Sir", backUrl: null });
    expect((await signIn(clientReturning(() => Promise.reject(new Error("no"))), location, history)).ok).toBe(false);
  });
  it("never keeps a malicious back address from storage", () => {
    saveSession({ token: "t", expiresAt: Date.now() + 60_000, teacherName: "x", backUrl: "javascript:alert(1)" });
    expect(loadSession()?.backUrl).toBeNull();
  });
});

describe("helpers", () => {
  it("explains errors in plain language", () => {
    expect(friendlyError(new ApiError(401, "unauthorized", "x"))).toMatch(/session ended/);
    expect(friendlyError(new ApiError(0, "network_error", "x"))).toMatch(/waking up/);
    expect(friendlyError(new ApiError(409, "duplicate_question", "already there"))).toBe("already there");
    expect(friendlyError(new Error("boom"))).toBe("Something went wrong.");
  });
  it("finds the Math Class address from config or from the sign-in link", () => {
    const s = { token: "t", expiresAt: 1, teacherName: "", backUrl: "https://m.example.test/teacher/hybrid/bank" };
    expect(mathClassBase({ apiBaseUrl: "x" }, s)).toBe("https://m.example.test");
    expect(mathClassBase({ apiBaseUrl: "x", mathClassUrl: "https://other.test/path" }, s)).toBe("https://other.test");
    expect(mathClassBase({ apiBaseUrl: "x" }, null)).toBeNull();
  });
});
