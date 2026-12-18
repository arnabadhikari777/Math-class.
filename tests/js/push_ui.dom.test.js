// Permission handling + subscription flow of the Web Push block in static/js/shell.js, in jsdom with a MOCKED browser
// (Notification, service worker, PushManager, fetch). It proves the page logic, not Chrome's or Android's behaviour.
// Run: npm i jsdom && node tests/js/push_ui.dom.test.js
const { JSDOM } = require('jsdom'); const fs = require('fs'); const path = require('path'); const assert = require('assert');
const src = fs.readFileSync(path.join(__dirname, '..', '..', 'static', 'js', 'shell.js'), 'utf8');
let pass = 0; const ok = (c, m) => { assert(c, m); pass++; console.log('ok -', m); };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const KEY = Buffer.from([4].concat(Array.from({ length: 64 }, (_, i) => i + 1))).toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const keyBytes = () => Uint8Array.from(Buffer.from(KEY.replace(/-/g, '+').replace(/_/g, '/'), 'base64'));

function mk(o) {
  const html = `<!doctype html><html><head><meta name="csrf-token" content="TOK"></head><body class="student-shell">
   <form action="/logout" method="POST" id="lo"><button type="submit">Log out</button></form>
   <div id="pushBox" hidden><span id="pushStatus"></span><button id="pushEnableBtn" hidden><i></i> Enable Notifications</button><button id="pushDisableBtn" hidden><i></i> Disable Notifications</button><p id="pushHelp" hidden></p></div>
   <div id="pushBoxS" hidden><span id="pushStatusS"></span><button id="pushEnableBtnS" hidden><i></i> Enable Notifications</button><button id="pushDisableBtnS" hidden><i></i> Disable Notifications</button><p id="pushHelpS" hidden></p></div></body></html>`;
  const dom = new JSDOM(html, { runScripts: 'outside-only', pretendToBeVisual: true, url: 'https://school.test/settings' });
  const w = dom.window, calls = [], toasts = [], state = { sub: o.sub || null, saved: !!o.saved, perm: o.perm, unsubscribed: 0, subscribed: 0, requested: 0 };
  w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} }); w.scrollTo = () => {};
  w.Notification = { get permission() { return state.perm; }, requestPermission: () => { state.requested++; return new Promise((res) => setTimeout(() => { if (o.answer === 'granted') state.perm = 'granted'; if (o.answer === 'denied') state.perm = 'denied'; res(o.answer); }, o.delay || 0)); } };
  w.PushManager = function () {};
  const mkSub = (k) => ({ endpoint: 'https://fcm.googleapis.com/fcm/send/dev1', options: { applicationServerKey: k.buffer.slice(k.byteOffset, k.byteOffset + k.byteLength) },
    toJSON() { return { endpoint: this.endpoint, keys: { p256dh: 'p', auth: 'a' } }; }, unsubscribe() { state.unsubscribed++; state.sub = null; return Promise.resolve(true); } });
  if (o.sub === 'current') state.sub = mkSub(keyBytes());
  if (o.sub === 'stale') state.sub = mkSub(new Uint8Array(65).fill(9));
  const reg = { pushManager: { getSubscription: () => Promise.resolve(state.sub), subscribe: (opt) => { state.subscribed++; state.sub = mkSub(opt.applicationServerKey); return Promise.resolve(state.sub); } } };
  Object.defineProperty(w.navigator, 'serviceWorker', { value: { ready: Promise.resolve(reg), getRegistration: () => Promise.resolve(reg) } });
  w.fetch = (u, opt) => { const body = opt && opt.body ? JSON.parse(opt.body) : null; calls.push([u, body]);
    const j = u === '/api/push/status' ? { ok: true, server_ready: o.serverReady !== false, preference_on: o.pref !== false, this_device_saved: state.saved, devices: 1 }
      : u === '/api/push/public-key' ? { publicKey: o.noKey ? '' : KEY } : { ok: true };
    if (u === '/api/push/subscribe') state.saved = true; if (u === '/api/push/unsubscribe') state.saved = false;
    return Promise.resolve({ ok: true, json: () => Promise.resolve(j) }); };
  w.AMC = { toast(t, m) { toasts.push([t, m]); } };
  w.addEventListener('error', (e) => console.log('PAGE ERR', e.message));
  w.eval(src); return { w, d: w.document, calls, toasts, state };
}
const txt = (d, id) => d.getElementById(id).textContent;
(async () => {
  // 1. blocked: no prompt is attempted, the person is told how to re-enable
  let t = mk({ perm: 'denied' }); await wait(60);
  ok(/Blocked/.test(txt(t.d, 'pushStatus')) && /Settings|settings|Permissions/.test(txt(t.d, 'pushHelp')), 'denied: status says Blocked and explains how to allow it again');
  ok(t.d.getElementById('pushEnableBtn').hidden && t.d.getElementById('pushDisableBtn').hidden, 'denied: no pointless Enable button');
  ok(txt(t.d, 'pushStatusS') === txt(t.d, 'pushStatus'), 'Settings box and bell box show the same state');

  // 2. default, nothing asked yet -> never prompts by itself
  t = mk({ perm: 'default' }); await wait(60);
  ok(t.state.requested === 0, 'default: the permission prompt is NOT opened without a tap');
  ok(/OFF for this device/.test(txt(t.d, 'pushStatus')) && /Not asked yet/.test(txt(t.d, 'pushHelp')), 'default: status says OFF and permission "Not asked yet"');

  // 3. user closes the prompt after thinking (>700 ms): informational toast, not an error, no subscription
  t = mk({ perm: 'default', answer: 'default', delay: 800 }); await wait(60);
  t.d.getElementById('pushEnableBtn').click(); await wait(1000);
  ok(t.toasts.length === 1 && t.toasts[0][0] === 'info' && /closed the permission box/.test(t.toasts[0][1]), 'dismissed prompt: friendly info message (no "not turned on" error)');
  ok(!t.calls.some((c) => c[0] === '/api/push/subscribe') && t.state.subscribed === 0, 'dismissed prompt: nothing is subscribed or saved');
  ok(t.state.requested === 1, 'dismissed prompt: asked exactly once');

  // 4. browser returns "default" instantly = it never showed the box: tell the truth and explain
  t = mk({ perm: 'default', answer: 'default', delay: 0 }); await wait(60);
  t.d.getElementById('pushEnableBtn').click(); await wait(200);
  ok(t.toasts[0][0] === 'warning' && /did not show the permission box/.test(t.toasts[0][1]), 'suppressed prompt: warning that explains the browser held it back');

  // 5. user taps Block
  t = mk({ perm: 'default', answer: 'denied', delay: 50 }); await wait(60);
  t.d.getElementById('pushEnableBtn').click(); await wait(300);
  ok(t.toasts[0][0] === 'warning' && /blocked/i.test(t.toasts[0][1]) && /Blocked/.test(txt(t.d, 'pushStatus')), 'denied from prompt: warning + status switches to Blocked');

  // 6. allow -> subscribe -> saved on the server -> status ON
  t = mk({ perm: 'default', answer: 'granted', delay: 50 }); await wait(60);
  t.d.getElementById('pushEnableBtn').click(); await wait(400);
  const saveCall = t.calls.find((c) => c[0] === '/api/push/subscribe');
  ok(saveCall && saveCall[1].endpoint.startsWith('https://fcm.googleapis.com/'), 'granted: the new subscription is POSTed to /api/push/subscribe');
  ok(t.toasts.some((x) => x[0] === 'success') && /ON for this device/.test(txt(t.d, 'pushStatus')) && !t.d.getElementById('pushDisableBtn').hidden, 'granted: success toast, status ON, Disable button available');
  ok(txt(t.d, 'pushStatusS') === txt(t.d, 'pushStatus'), 'Settings box follows the same state');

  // 7. subscription made with another VAPID key is replaced, not reused
  t = mk({ perm: 'granted', sub: 'stale', saved: true }); await wait(60);
  t.d.getElementById('pushEnableBtn').hidden = false; t.d.getElementById('pushEnableBtn').click(); await wait(400);
  ok(t.state.unsubscribed === 1 && t.state.subscribed === 1, 'stale-key subscription is unsubscribed and re-created with the current key');
  t = mk({ perm: 'granted', sub: 'current', saved: false }); await wait(80);
  ok(t.calls.some((c) => c[0] === '/api/push/subscribe'), 'on page load an existing browser subscription is re-saved for the signed-in student');

  // 8. permission granted but the preference is off -> not confused with the browser permission
  t = mk({ perm: 'granted', sub: 'current', saved: true, pref: false }); await wait(80);
  ok(/switched off in your settings/.test(txt(t.d, 'pushStatus')) && /Allowed/.test(txt(t.d, 'pushHelp')), 'preference off + permission granted: both facts are shown separately');

  // 9. server without VAPID keys
  t = mk({ perm: 'granted', sub: 'current', saved: true, serverReady: false }); await wait(80);
  ok(/Not available/.test(txt(t.d, 'pushStatus')) && t.d.getElementById('pushEnableBtn').hidden, 'server not configured: honest message, no Enable button');

  // 10. disable removes this device only
  t = mk({ perm: 'granted', sub: 'current', saved: true }); await wait(80);
  t.d.getElementById('pushDisableBtn').click(); await wait(300);
  ok(t.state.unsubscribed === 1 && t.calls.some((c) => c[0] === '/api/push/unsubscribe' && c[1].endpoint.endsWith('/dev1')), 'disable: browser unsubscribed and this endpoint removed on the server');
  ok(/OFF for this device/.test(txt(t.d, 'pushStatus')), 'disable: status returns to OFF');

  // 11. logout detaches this device first (and the browser keeps its subscription for the next sign-in)
  t = mk({ perm: 'granted', sub: 'current', saved: true }); await wait(80);
  let submitted = 0; t.d.getElementById('lo').submit = () => { submitted++; };
  t.d.getElementById('lo').dispatchEvent(new t.w.Event('submit', { cancelable: true })); await wait(300);
  ok(t.calls.some((c) => c[0] === '/api/push/unsubscribe') && submitted === 1 && t.state.unsubscribed === 0, 'logout: device detached on the server, then the logout form is submitted; browser subscription kept');
  console.log('\n' + pass + ' push UI checks passed (mocked browser, not a device)');
  process.exit(0);
})().catch((e) => { console.error('FAIL', e.message); process.exit(1); });
