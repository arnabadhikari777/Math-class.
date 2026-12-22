// Runs static/sw.js in node with a stubbed ServiceWorkerGlobalScope. This is a SIMULATION of the worker's own logic:
// it does not involve a browser, Chrome's push service or an Android device.
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert');
const src = fs.readFileSync(path.join(__dirname, '..', '..', 'static', 'sw.js'), 'utf8');
const listeners = {}, shown = [], opened = [], cachePuts = [], deleted = [];
const store = { 'old-cache': 1, 'unpredictable-class-v16': 1 };
const client = { url: 'https://school.test/dashboard', focus() { return Promise.resolve(this); }, navigate(u) { opened.push(['navigate', u]); return Promise.resolve(this); } };
const sandbox = {
  URL, Promise, console, setTimeout, JSON, String, Object,
  self: { location: { origin: 'https://school.test' }, addEventListener: (n, f) => { listeners[n] = f; }, skipWaiting: () => Promise.resolve(),
          registration: { showNotification: (t, o) => { shown.push([t, o]); return Promise.resolve(); } } },
  caches: { open: () => Promise.resolve({ add: () => Promise.resolve(), put: (r, c) => { cachePuts.push(r.url); return Promise.resolve(); } }),
            keys: () => Promise.resolve(Object.keys(store)), delete: (k) => { deleted.push(k); return Promise.resolve(true); }, match: () => Promise.resolve(undefined) },
  clients: { matchAll: () => Promise.resolve([client]), claim: () => Promise.resolve(), openWindow: (u) => { opened.push(['open', u]); return Promise.resolve(); } },
  fetch: (r) => Promise.resolve({ status: 200, type: 'basic', clone() { return this; } }),
};
sandbox.self.clients = sandbox.clients; sandbox.self.caches = sandbox.caches;
vm.createContext(sandbox); vm.runInContext(src, sandbox);
let n = 0; const ok = (c, m) => { assert(c, m); n++; console.log('ok -', m); };
const run = async (name, ev) => { let p; ev.waitUntil = (x) => { p = x; }; listeners[name](ev); await p; };
(async () => {
  await run('activate', {});
  ok(deleted.includes('old-cache') && !deleted.includes('unpredictable-class-v16'), 'activate deletes stale caches only');
  await run('push', { data: { json: () => ({ title: 'Chat request', body: 'Sam wants to chat', url: '/chat?tab=requests', tag: 't1', icon: '/static/icons/icon-192.png' }) } });
  ok(shown[0][0] === 'Chat request' && shown[0][1].data.url === '/chat?tab=requests' && shown[0][1].tag === 't1', 'push shows a notification with title, tag and target');
  ok(shown[0][1].badge === '/static/icons/icon-96.png', 'badge icon is the transparent circle, not a square');
  await run('push', { data: null });
  ok(shown[1][0] === 'Unpredictable Class', 'a push without data falls back to the new brand name');
  await run('push', { data: { json: () => ({ title: 'x', url: 'https://evil.example/phish', icon: 'https://evil.example/i.png' }) } });
  ok(shown[2][1].data.url === '/' && shown[2][1].icon === '/static/icons/icon-192.png', 'off-site click target and icon are replaced by safe defaults');
  let closed = 0;
  await run('notificationclick', { notification: { close() { closed++; }, data: { url: '/chat/7' } } });
  ok(closed === 1 && opened.some((o) => o[0] === 'navigate' && o[1] === '/chat/7'), 'clicking focuses the open app and navigates to the right page');
  sandbox.clients.matchAll = () => Promise.resolve([]);
  await run('notificationclick', { notification: { close() {}, data: { url: '/doubts/3' } } });
  ok(opened.some((o) => o[0] === 'open' && o[1] === '/doubts/3'), 'with the app closed, clicking opens a new window on the right page');
  // fetch handling: only /static/ GETs are answered by the worker, so pages / API responses are never cached
  const responded = [];
  const f = (url, method = 'GET') => { const ev = { request: { method, url }, respondWith: (p) => responded.push(url) }; listeners.fetch(ev); return ev; };
  f('https://school.test/dashboard'); f('https://school.test/api/notifications'); f('https://school.test/teacher/dashboard');
  f('https://school.test/static/css/app.css', 'POST'); f('https://other.test/static/x.js');
  ok(responded.length === 0, 'dashboard, API, teacher pages, POSTs and other origins are left to the network (never cached)');
  f('https://school.test/static/css/app.css');
  ok(responded.length === 1, 'public static files are served by the worker');
  console.log('\n' + n + ' service-worker checks passed (simulation, not a device)');
})().catch((e) => { console.error('FAIL', e); process.exit(1); });
