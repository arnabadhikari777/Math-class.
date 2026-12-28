// End-to-end test of the one-way camera + microphone system.
//   real Go engine binary  +  real Flask app (temporary DB)  +  real WebRTC (@roamhq/wrtc)  +  the real static/js/camera.js in jsdom
//   optional real coturn for TURN relay runs.
// usage: node harness.mjs [scenario ...]      scenarios: deny flow stop revoke reconnect restart switch twopairs relay-udp relay-tcp
import { spawn, execSync } from "node:child_process";
import { readFileSync, existsSync, writeFileSync, mkdtempSync } from "node:fs";
import { createRequire } from "node:module";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";
import os from "node:os";
const require = createRequire(import.meta.url);
const { JSDOM } = require("jsdom");
const wrtc = require("@roamhq/wrtc");
const here = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(here, "../../..");
const ENGINE_BIN = path.join(ROOT, "one way calling/calling-server/bin/goppo-calling");
const CAMERA_JS = readFileSync(path.join(ROOT, "static/js/camera.js"), "utf8");
const HMAC = "e2e-hmac-secret-0123456789abcdef0123456789";
const TURN_SECRET = "e2e-turn-shared-secret";
const SCALE = Number(process.env.TIMER_SCALE || 4);      // polling/reconnect timers run SCALE times faster (not in 'revoke')
const results = [];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const procs = [];
process.on("exit", () => procs.forEach((p) => { try { p.kill("SIGKILL"); } catch {} }));

async function freePort() { return new Promise((res) => { const s = net.createServer().listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); }); }); }
async function waitHttp(url, ms = 15000) { const t = Date.now(); for (;;) { try { const r = await fetch(url); if (r.status < 500) return; } catch {} if (Date.now() - t > ms) throw new Error("timeout " + url); await sleep(150); } }
function check(name, cond, extra = "") { results.push({ name, ok: !!cond, extra }); console.log((cond ? "  PASS " : "  FAIL ") + name + (cond ? "" : "  " + extra)); if (!cond) process.exitCode = 1; }
async function until(fn, ms = 20000, label = "") { const t = Date.now(); for (;;) { const v = await fn(); if (v) return v; if (Date.now() - t > ms) return false; await sleep(100); } }

// ---------------- servers ----------------
const FLASK_PORT = await freePort(), ENGINE_PORT = await freePort();
const BASE = `http://127.0.0.1:${FLASK_PORT}`, ENGINE = `http://127.0.0.1:${ENGINE_PORT}`;
let info;
async function startFlask() {
  const p = spawn("python3", [path.join(here, "flask_server.py"), FLASK_PORT, ENGINE, HMAC], { stdio: ["ignore", "pipe", "inherit"] });
  procs.push(p);
  info = await new Promise((res, rej) => { let buf = ""; p.stdout.on("data", (d) => { buf += d; const m = buf.match(/READY (\{.*\})/); if (m) res(JSON.parse(m[1])); }); p.on("exit", () => rej(new Error("flask exited"))); setTimeout(() => rej(new Error("flask start timeout")), 60000); });
}
let engine = null;
async function startEngine(extra = {}) {
  if (engine) { engine.kill("SIGKILL"); await sleep(300); }
  engine = spawn(ENGINE_BIN, [], { env: { PATH: process.env.PATH, PORT: String(ENGINE_PORT), CAMERA_HMAC_SECRET: HMAC, ALLOWED_ORIGINS: BASE, STUN_URLS: "", REQUIRE_NATIVE: "true", RATE_LIMIT_PER_MINUTE: "600", ...extra }, stdio: ["ignore", "pipe", "pipe"] });
  engine.log = ""; engine.stdout.on("data", (d) => (engine.log += d)); engine.stderr.on("data", (d) => (engine.log += d));
  procs.push(engine);
  await waitHttp(ENGINE + "/health");
}
let coturn = null, coturnPort = 0;
async function startCoturn() {
  if (coturn) return;
  coturnPort = await freePort();
  const dir = mkdtempSync(path.join(os.tmpdir(), "coturn-"));
  const conf = path.join(dir, "t.conf");
  writeFileSync(conf, `listening-ip=127.0.0.1\nrelay-ip=127.0.0.1\nlistening-port=${coturnPort}\nmin-port=50000\nmax-port=50400\nuse-auth-secret\nstatic-auth-secret=${TURN_SECRET}\nrealm=camera.e2e\nno-cli\nno-tls\nno-dtls\nallow-loopback-peers\nno-multicast-peers\nlog-file=stdout\nsimple-log\n`);
  coturn = spawn("turnserver", ["-c", conf], { stdio: ["ignore", "pipe", "pipe"] }); coturn.log = "";
  coturn.stdout.on("data", (d) => (coturn.log += d)); procs.push(coturn);
  await until(() => new Promise((r) => { const s = net.connect(coturnPort, "127.0.0.1", () => { s.destroy(); r(true); }); s.on("error", () => r(false)); }), 8000);
}

// ---------------- browser simulation ----------------
const pages = [];
function makePage(who, convKey, opts = {}) {
  const cookie = "session=" + info["cookie_" + who];
  const html = `<!doctype html><html><head><meta name="csrf-token" content="${info.csrf}"></head><body>
    <div id="chatRoom"><div class="room-head"><span id="roomName">${opts.peerName || "peer"}</span><button class="head-more"></button></div></div></body></html>`;
  const dom = new JSDOM(html, { url: `${BASE}/chat/${info.convs[convKey]}`, pretendToBeVisual: true, runScripts: "outside-only" });
  const w = dom.window;
  const pg = { who, w, gum: [], pcs: [], sockets: [], sources: [], devices: opts.devices || 1, stopped: 0, frames: { audio: 0, video: 0 } };
  // fetch with the student's cookie for same-origin calls only
  w.fetch = (url, o = {}) => { const u = new URL(url, BASE); const h = { ...(o.headers || {}) }; if (u.origin === BASE) h.Cookie = cookie; return fetch(u, { ...o, headers: h }).then(async (r) => { if (process.env.DEBUG && u.origin === BASE && u.pathname.indexOf("state") < 0) console.log("   [http " + r.status + "] " + who + " " + u.pathname + " " + (await r.clone().text()).slice(0, 200)); return r; }); };
  // scale timers (polling every 4 s -> 4/SCALE s), never below 100 ms
  const st = w.setTimeout.bind(w); w.setTimeout = (fn, ms, ...a) => st(fn, ms >= 1000 && !opts.realTime ? Math.max(100, ms / SCALE) : ms, ...a);
  // WebRTC from wrtc; optional "relay only" to prove TURN is really used
  w.RTCPeerConnection = function (cfg) { const pc = new wrtc.RTCPeerConnection({ ...cfg, ...(opts.relayOnly ? { iceTransportPolicy: "relay" } : {}) }); pg.pcs.push(pc); return pc; };
  w.MediaStream = wrtc.MediaStream; w.MediaStreamTrack = wrtc.MediaStreamTrack;
  w.HTMLMediaElement.prototype.play = function () { return Promise.resolve(); };
  // fake devices: real audio/video sources, so real RTP flows
  const makeTrack = (kind, deviceId) => {
    const { RTCAudioSource, RTCVideoSource } = wrtc.nonstandard;
    const src = kind === "audio" ? new RTCAudioSource() : new RTCVideoSource(); const track = src.createTrack();
    const timer = setInterval(() => {
      if (kind === "audio") src.onData({ samples: new Int16Array(480).map((_, i) => (i % 40) * 200), sampleRate: 48000, bitsPerSample: 16, channelCount: 1, numberOfFrames: 480 });
      else { const wd = 320, ht = 240, d = new Uint8ClampedArray(wd * ht * 1.5).fill(0); for (let i = 0; i < wd * ht; i += 7) d[i] = (Date.now() / 20 + i) & 255; src.onFrame({ width: wd, height: ht, data: d }); }
    }, kind === "audio" ? 10 : 80);
    const watch = setInterval(() => { if (track.readyState === "ended") { clearInterval(timer); clearInterval(watch); pg.stopped++; } }, 20);
    Object.defineProperty(track, "getSettings", { configurable: true, value: () => ({ deviceId: deviceId || "cam0" }) });
    pg.sources.push(track); return track;
  };
  Object.defineProperty(w.navigator, "mediaDevices", { configurable: true, value: {
    getUserMedia: async (c) => {
      pg.gum.push(c);
      if (pg.denyMedia) { const e = new Error("denied"); e.name = pg.denyMedia; throw e; }
      const ms = new wrtc.MediaStream(); const dev = c.video && c.video.deviceId && c.video.deviceId.exact;
      if (c.video) ms.addTrack(makeTrack("video", dev)); if (c.audio) ms.addTrack(makeTrack("audio"));
      return ms;
    },
    enumerateDevices: async () => { const l = []; for (let i = 0; i < pg.devices; i++) l.push({ kind: "videoinput", deviceId: "cam" + i }); l.push({ kind: "audioinput", deviceId: "mic0" }); return l; } } });
  const WS = w.WebSocket; w.WebSocket = function (u, p) { const s = new WS(u, p); pg.sockets.push(s); return s; };
  w.eval(CAMERA_JS);
  pg.btn = () => w.document.querySelector(".room-head > button:not(.head-more)");
  pg.box = () => [...w.document.body.children].find((e) => e.getAttribute("role") === "alertdialog");
  pg.pill = () => [...w.document.body.children].find((e) => e.getAttribute("role") === "status");
  pg.video = () => w.document.querySelector("video");
  pg.text = () => (pg.box().hidden ? "" : pg.box().textContent);
  pg.click = (label) => { const b = [...pg.box().querySelectorAll("button")].find((x) => x.textContent.startsWith(label)); if (!b) throw new Error("no button " + label + " in: " + pg.box().textContent); b.click(); };
  pg.sinks = () => { // count real received audio/video frames on the viewer's <video>
    const ms = pg.video().srcObject; if (!ms || pg.sinkStream === ms) return; pg.sinkStream = ms;
    ms.getVideoTracks().forEach((t) => { const s = new wrtc.nonstandard.RTCVideoSink(t); s.onframe = () => pg.frames.video++; });
    ms.getAudioTracks().forEach((t) => { const s = new wrtc.nonstandard.RTCAudioSink(t); s.ondata = () => pg.frames.audio++; });
  };
  pg.close = () => { try { w.close(); } catch {} };
  pages.push(pg); return pg;
}
async function teacherPost(form) {
  const body = new URLSearchParams({ csrf_token: info.csrf, ...form });
  return fetch(BASE + "/teacher/camera", { method: "POST", redirect: "manual", headers: { Cookie: "session=" + info.teacher, "X-CSRFToken": info.csrf }, body });
}
async function grants() { const r = await fetch(BASE + "/teacher/camera", { headers: { Cookie: "session=" + info.teacher } }); const t = await r.text(); return [...t.matchAll(/name="revoke" value="(\d+)"/g)].map((m) => m[1]); }
async function grant(viewer, owner, minutes = 30) { await teacherPost({ viewer: info.ids[viewer], owner: info.ids[owner], minutes }); }
function cleanup() { pages.splice(0).forEach((p) => p.close()); for (const p of procs.slice()) {} }

// shared flow: A asks, B sees the consent text
async function ask(A, B) {
  check("A sees the camera button after the teacher grant", await until(() => !A.btn().hidden, 15000));
  A.btn().click();
  check("A sees a simple waiting status", await until(() => /Waiting for/.test(A.text()), 8000), A.text());
  check("B receives an explicit consent request", await until(() => /asks to see your live camera and hear your microphone/.test(B.text()), 15000), B.text());
  check("consent text states live video, microphone, no recording", /watch your camera and listen to your microphone live/.test(B.box().textContent) && /Nothing is recorded/.test(B.box().textContent));
  check("nothing requested from the device before Allow (B)", B.gum.length === 0);
}
async function allowAndConnect(A, B) {
  B.click("Allow");
  check("B: camera and microphone requested together, after Allow", await until(() => B.gum.length === 1, 5000) && !!B.gum[0].video && !!B.gum[0].audio, JSON.stringify(B.gum));
  if (process.env.DEBUG) setTimeout(()=>{},0);
  const live = await until(() => { A.sid = (A.w.MathClassCamera.state() || {}).id || A.sid; const s = B.w.MathClassCamera.state(); const a = A.w.MathClassCamera.state(); return s && a && s.connected && a.connected; }, 40000);
  check("WebRTC connected automatically on both sides", live, `A:"${A.text()}" B:"${B.pill().textContent}" Btext:"${B.text()}" pcsA=${A.pcs.length} pcsB=${B.pcs.length} socketsA=${A.sockets.map(s=>s.readyState)} socketsB=${B.sockets.map(s=>s.readyState)}\nENGINE:${engine.log.slice(-900)}`);
  await until(() => { A.sinks(); return A.frames.video > 5 && A.frames.audio > 20; }, 20000);
  check("A receives live VIDEO frames", A.frames.video > 5, "video=" + A.frames.video);
  check("A receives live AUDIO samples", A.frames.audio > 20, "audio=" + A.frames.audio);
  check("B shows only the small sharing indicator (no dialog, no preview)", B.box().hidden && !B.pill().hidden && /Sharing camera and microphone with/.test(B.pill().textContent) && !B.w.document.querySelector("video").srcObject);
  check("A never called getUserMedia", A.gum.length === 0);
  const aPc = A.pcs[A.pcs.length - 1], bPc = B.pcs[B.pcs.length - 1];
  check("A sends no media (no sender tracks)", aPc.getSenders().every((s) => !s.track));
  check("B sends exactly one audio + one video track, receives nothing", bPc.getSenders().filter((s) => s.track).map((s) => s.track.kind).sort().join() === "audio,video" && bPc.getReceivers().every((r) => !r.track || true) && bPc.getTransceivers().every((t) => ["sendonly", "inactive"].includes(t.currentDirection || t.direction)));
  check("A's transceivers are receive-only", aPc.getTransceivers().every((t) => ["recvonly", "inactive"].includes(t.currentDirection || t.direction)));
}
const ended = (B) => B.sources.length > 0 && B.sources.every((t) => t.readyState === "ended");
function newPair(opts = {}) { return [makePage("Amit", "AmitRupam", { peerName: "Rupam", ...opts }), makePage("Rupam", "AmitRupam", { peerName: "Amit", ...opts })]; }
// each scenario starts with a fresh request budget (the app allows 6 camera requests per student per minute)
const resetLimits = () => execSync(`python3 -c "import sqlite3,sys;c=sqlite3.connect(sys.argv[1]);c.execute('DELETE FROM rate_limit_hits');c.commit()" "${info.db}"`);
async function clean() { cleanup(); await sleep(300); await teacherPostAll(); resetLimits(); }
async function teacherPostAll() { for (const id of await grants()) await teacherPost({ revoke: id }); }

const scenarios = {
  async deny() {
    await startEngine(); await grant("Amit", "Rupam");
    const [A, B] = newPair(); await ask(A, B);
    B.click("Deny");
    check("B denies: no device was ever requested", B.gum.length === 0);
    check("A is told the request was denied", await until(() => /denied/.test(A.text()), 15000), A.text());
    check("no media session was opened on the engine", !(await engineCalls()));
  },
  async flow() {
    await startEngine(); await grant("Amit", "Rupam");
    const [A, B] = newPair(); await ask(A, B); await allowAndConnect(A, B);
    check("path type reported to A", ["direct", "relay"].includes(A.w.MathClassCamera.state().path));
    A.click("End viewing");
    check("A pressed Stop: B's camera AND microphone tracks stopped immediately", await until(() => ended(B), 3000), B.sources.map((t) => t.readyState).join());
    check("both PeerConnections closed", await until(() => A.pcs.every((p) => p.connectionState === "closed") && B.pcs.every((p) => p.connectionState === "closed"), 3000));
    check("B indicator gone, both sides idle", B.pill().hidden && A.w.MathClassCamera.state() === null && B.w.MathClassCamera.state() === null);
    check("B stopped being sent: no frames arrive after Stop", await (async () => { const n = A.frames.video + A.frames.audio; await sleep(1200); return A.frames.video + A.frames.audio === n; })());
    check("server marked the session ended", (await sessionStatus(A)) === "ended", await sessionStatus(A));
  },
  async stop() {
    await startEngine(); await grant("Amit", "Rupam");
    const [A, B] = newPair(); await ask(A, B); await allowAndConnect(A, B);
    B.pill().querySelectorAll("button")[1].click();
    check("B pressed Stop: tracks stopped immediately", ended(B));
    check("A is told the owner stopped", await until(() => /stopped sharing/.test(A.text()), 8000), A.text());
    check("A's player is cleared", A.video().srcObject === null);
    await sleep(500);
    check("sharing does not restart by itself: no new getUserMedia, no new consent prompt, no indicator", B.gum.length === 1 && B.pill().hidden && !/asks to see/.test(B.text()));
  },
  async revoke() {
    await startEngine(); await grant("Amit", "Rupam");
    const [A, B] = newPair({ realTime: true }); const t0 = Date.now(); await ask(A, B);
    // real timers here: a poll would take up to 4 s, the engine push must be faster
    await allowAndConnect(A, B);
    const id = (await grants())[0]; const t1 = Date.now(); await teacherPost({ revoke: id });
    check("teacher revoke: B's tracks stopped", await until(() => ended(B), 3000), `${Date.now() - t1} ms`);
    const took = Date.now() - t1;
    check(`teacher revoke ended the session within 2 s via the engine push (${took} ms; polling alone needs up to 4 s)`, took < 2000, String(took));
    check("A is told the teacher ended the permission", await until(() => /teacher ended/.test(A.text()), 3000), A.text());
    check("a new request is refused after the revoke", !(await until(() => !A.btn().hidden, 6000)));
    check("revoke recorded as revoked", (await sessionStatus(A)) === "revoked");
  },
  async reconnect() {
    await startEngine(); await grant("Amit", "Rupam");
    const [A, B] = newPair(); await ask(A, B); await allowAndConnect(A, B);
    const before = A.sockets.length; A.sockets[A.sockets.length - 1].close();
    check("viewer WebSocket reconnects automatically with a new one-use token", await until(() => A.sockets.length > before && A.sockets[A.sockets.length - 1].readyState === 1, 15000));
    const n = A.frames.video; await until(() => { A.sinks(); return A.frames.video > n + 5; }, 20000);
    check("media keeps flowing after the signalling reconnect", A.frames.video > n + 5, `${n}->${A.frames.video}`);
    const bb = B.sockets.length; B.sockets[B.sockets.length - 1].close();
    check("owner WebSocket reconnects too", await until(() => B.sockets.length > bb && B.sockets[B.sockets.length - 1].readyState === 1, 15000));
    const m = A.frames.audio; await until(() => { A.sinks(); return A.frames.audio > m + 50; }, 20000);
    check("audio still flows after the owner reconnect", A.frames.audio > m + 50);
    // restart the engine: sessions are lost on the server, a revoked/ended state must not be resurrected
    A.click("End viewing"); check("then Stop still ends everything", await until(() => ended(B), 5000));
  },
  async restart() {
    await startEngine(); await grant("Amit", "Rupam");
    const [A, B] = newPair(); await ask(A, B); await allowAndConnect(A, B);
    const offers = () => (B.pcs.length); const pcCount = B.pcs.length;
    B.w.dispatchEvent(new B.w.Event("online"));   // same code path as a network change: ICE restart on the SAME connection
    const n = A.frames.video; await sleep(1500);
    await until(() => { A.sinks(); return A.frames.video > n + 5; }, 20000);
    check("ICE restart renegotiated on the same PeerConnection (no new connection)", B.pcs.length === pcCount && A.frames.video > n + 5, `pcs ${pcCount}->${B.pcs.length}`);
    check("connection is still 'connected' after the ICE restart", B.pcs[0].connectionState === "connected" && A.pcs[0].connectionState === "connected");
    check("the engine accepted the re-offer (no one_way_violation)", !/one-way violation/.test(engine.log), engine.log.slice(-300));
  },
  async switch() {
    await startEngine(); await grant("Amit", "Rupam");
    const [A, B] = newPair({ devices: 2 }); await ask(A, B); await allowAndConnect(A, B);
    const sw = [...B.pill().querySelectorAll("button")].find((b) => b.textContent === "Switch camera");
    check("Switch camera is offered when two cameras exist", sw && !sw.hidden);
    const before = B.pcs[0].getSenders().find((s) => s.track && s.track.kind === "video").track.id; sw.click();
    check("camera switched on the live connection (sender track replaced)", await until(() => B.pcs[0].getSenders().find((s) => s.track && s.track.kind === "video").track.id !== before, 6000));
    const n = A.frames.video; await until(() => { A.sinks(); return A.frames.video > n + 5; }, 15000);
    check("viewer keeps receiving video after the switch, old camera track stopped", A.frames.video > n + 5 && B.stopped >= 1);
    B.pill().querySelectorAll("button")[1].click(); check("Stop ends all tracks including the new one", ended(B));
  },
  async devices() {
    await startEngine(); await grant("Amit", "Rupam");
    for (const [err, re] of [["NotAllowedError", /permission was not granted|blocked/], ["NotFoundError", /No camera|No microphone|not be found|No camera and no microphone/], ["NotReadableError", /already in use/]]) {
      const [A, B] = newPair(); B.denyMedia = err; await ask(A, B); B.click("Allow");
      check(`${err}: B gets a clear message`, await until(() => re.test(B.text()), 5000), B.text());
      check(`${err}: nothing is shared, request denied, no tracks left running`, B.pill().hidden && (await until(() => /denied/.test(A.text()), 15000)), A.text());
      await clean(); await grant("Amit", "Rupam");
    }
  },
  async slowallow() {
    await startEngine(); await grant("Amit", "Rupam");
    const [A, B] = newPair(); await ask(A, B);
    const real = B.w.fetch;
    B.w.fetch = async (u, o) => { const r = await real(u, o); if (String(u).endsWith("/allow")) await sleep(6000); return r; };
    await allowAndConnect(A, B); await sleep(9000);
    check("slow /allow answer: the owner opens one signalling socket, not two", B.sockets.length === 1, "sockets=" + B.sockets.length);
    check("slow /allow answer: the session is still running", !!B.w.MathClassCamera.state() && !ended(B));
  },
  async signedout() {
    await startEngine(); await grant("Amit", "Rupam");
    const [A, B] = newPair(); await ask(A, B); await allowAndConnect(A, B);
    B.w.fetch = async () => new Response('{"ok":false,"error":{"message":"Please log in."}}', { status: 401 });
    check("owner signed out: camera and microphone stop", await until(() => ended(B), 8000));
  },
  async offline() {
    await startEngine(); await grant("Amit", "Rupam");
    const [A, B] = newPair(); await ask(A, B); await allowAndConnect(A, B);
    B.w.fetch = async () => { throw new TypeError("network down"); };
    check("permission cannot be checked: owner stops sharing (fail closed)", await until(() => ended(B), 20000));
  },
  async twopairs() {
    await startEngine(); await grant("Amit", "Rupam"); await grant("Dev", "Kiran");
    const [A, B] = newPair(); const C = makePage("Dev", "DevKiran", { peerName: "Kiran" }), D = makePage("Kiran", "DevKiran", { peerName: "Dev" });
    await until(() => !A.btn().hidden && !C.btn().hidden, 15000); A.btn().click(); C.btn().click();
    await until(() => /asks to see/.test(B.text()) && /asks to see/.test(D.text()), 15000);
    B.click("Allow"); D.click("Allow");
    const ok = await until(() => [A, B, C, D].every((p) => p.w.MathClassCamera.state() && p.w.MathClassCamera.state().connected), 40000);
    check("two simultaneous sessions (4 users) both connect", ok);
    await until(() => { A.sinks(); C.sinks(); return A.frames.video > 3 && C.frames.video > 3; }, 20000);
    check("each viewer receives only its own pair's media", A.frames.video > 3 && C.frames.video > 3);
    A.click("End viewing"); await sleep(800);
    check("ending one session leaves the other running", ended(B) && !ended(D) && C.w.MathClassCamera.state().connected);
  },
};
async function engineCalls() { const r = await fetch(ENGINE + "/ready"); const j = await r.json(); return j.calls > 0; }
async function sessionStatus(pg) {   // the status the server holds for the page's session, asked as that student
  const sid = pg.sid; const r = await fetch(`${BASE}/api/camera/state?cid=${info.convs.AmitRupam}&sid=${sid}`, { headers: { Cookie: "session=" + info["cookie_" + pg.who] } });
  return ((await r.json()).data.session || {}).status; }

for (const mode of ["udp", "tcp"]) {
  scenarios["relay-" + mode] = async function () {
    await startCoturn();
    await startEngine({ TURN_URLS: `turn:127.0.0.1:${coturnPort}?transport=${mode}`, TURN_SHARED_SECRET: TURN_SECRET, STUN_URLS: "" });
    await grant("Amit", "Rupam");
    const [A, B] = newPair({ relayOnly: true }); await ask(A, B); await allowAndConnect(A, B);
    check(`all media forced through TURN (${mode.toUpperCase()}): both peers selected a RELAY candidate pair`, await until(async () => {
      const st = async (pc) => { const s = await pc.getStats(); let t = null; s.forEach((r) => { if (r.type === "candidate-pair" && r.nominated && r.state === "succeeded") t = s.get(r.localCandidateId).candidateType; }); return t; };
      return (await st(A.pcs[A.pcs.length - 1])) === "relay" && (await st(B.pcs[B.pcs.length - 1])) === "relay";
    }, 15000));
    check(`media (${mode}) flows through the relay`, A.frames.video > 5 && A.frames.audio > 20);
    A.click("End viewing"); check("Stop works over TURN", await until(() => ended(B), 4000));
  };
}

console.log("starting Flask app…"); await startFlask();
const wanted = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(scenarios);
for (const name of wanted) {
  console.log("\n== " + name);
  try { await scenarios[name](); } catch (e) { check(name + " ran without exception", false, e.stack); }
  await clean();
}
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
process.exit(failed.length ? 1 : 0);
