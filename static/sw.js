const CACHE_NAME = 'unpredictable-class-v16';

// Only truly static, non-login-dependent assets are safe to precache.
// '/' and '/download' were removed on purpose: those pages render
// differently depending on whether the student is logged in, so caching
// them meant the app could keep showing a stale "Login" page forever,
// even after a successful login.
const PRECACHE = [
  '/static/manifest.json',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
  '/static/icons/icon-192-maskable.png',
  '/static/icons/icon-512-maskable.png',
  '/static/icons/icon-180.png',
  '/static/icons/icon-96.png'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    // one missing file must not stop the worker (and with it, push) from installing
    caches.open(CACHE_NAME).then((cache) => Promise.all(PRECACHE.map((u) => cache.add(u).catch(() => {})))).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

// --- "Delivered" acknowledgement for chat pushes ---
// Sent only AFTER the notification was really shown on this device. A failed send is kept in IndexedDB and retried
// (Background Sync where the browser has it, otherwise on the next push / activation / page visit).
const ACK_URL = '/api/chat/push-ack';

function ackStore(mode, work) {
  if (!self.indexedDB) return Promise.resolve(null);
  return new Promise((resolve) => {
    const open = self.indexedDB.open('uc-push-acks', 1);
    open.onupgradeneeded = () => open.result.createObjectStore('acks');
    open.onerror = () => resolve(null);
    open.onsuccess = () => {
      const db = open.result;
      const tx = db.transaction('acks', mode);
      const req = work(tx.objectStore('acks'));
      tx.oncomplete = () => { db.close(); resolve(req ? req.result : null); };
      tx.onerror = tx.onabort = () => { db.close(); resolve(null); };
    };
  });
}

// true = finished (accepted, or refused for good); false = try again later
function postAck(token) {
  return fetch(ACK_URL, {
    method: 'POST', credentials: 'omit', cache: 'no-store',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token: token })
  }).then((r) => r.ok || (r.status >= 400 && r.status < 500 && r.status !== 429)).catch(() => false);
}

function flushAcks() {
  return ackStore('readonly', (s) => s.getAllKeys()).then((keys) =>
    (keys || []).reduce((chain, token) => chain.then(() =>
      postAck(token).then((done) => done ? ackStore('readwrite', (s) => s.delete(token)) : null)), Promise.resolve()));
}

function acknowledge(token) {
  return postAck(token).then((done) => {
    if (done) return flushAcks();
    return ackStore('readwrite', (s) => s.put(Date.now(), token)).then(() => {
      if (self.registration.sync) return self.registration.sync.register('push-ack').catch(() => {});
    });
  });
}

self.addEventListener('sync', (event) => { if (event.tag === 'push-ack') event.waitUntil(flushAcks()); });
self.addEventListener('message', (event) => { if (event.data === 'flush-acks') event.waitUntil(flushAcks()); });

// --- Real push notifications ---
// Fired by the browser when the server sends a push message (via VAPID),
// even if this site/app isn't open. Shows a system notification on the
// student's phone/laptop.
// Only same-origin pages may be opened from a notification.
function safePath(value) {
  try {
    const u = new URL(String(value || '/'), self.location.origin);
    return u.origin === self.location.origin ? u.pathname + u.search + u.hash : '/';
  } catch (e) { return '/'; }
}

self.addEventListener('push', (event) => {
  const data = { title: 'Unpredictable Class', body: 'You have a new update.', url: '/' };
  try {
    const sent = event.data ? event.data.json() : null;
    if (sent && typeof sent === 'object') Object.assign(data, sent);
  } catch (e) { /* malformed payload: show the safe fallback */ }
  const icon = String(data.icon || '').startsWith('/static/') ? data.icon : '/static/icons/icon-192.png';
  const options = {
    body: String(data.body || ''),
    icon: icon,
    badge: '/static/icons/icon-96.png',
    data: { url: safePath(data.url) },
    vibrate: [100, 50, 100]
  };
  if (data.tag) options.tag = String(data.tag);   // the same event twice replaces itself
  let shown = self.registration.showNotification(String(data.title || 'Unpredictable Class'), options);
  if (data.ack) shown = Promise.resolve(shown).then(() => acknowledge(String(data.ack)));
  event.waitUntil(shown);
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const targetUrl = safePath(event.notification.data && event.notification.data.url);
  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then((windowClients) => {
      for (const client of windowClients) {
        if (new URL(client.url).origin === self.location.origin && 'focus' in client) {
          return client.focus().then((c) => c.navigate(targetUrl)).catch(() => clients.openWindow(targetUrl));
        }
      }
      if (clients.openWindow) return clients.openWindow(targetUrl);
    })
  );
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;

  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;

  // Only public, per-user-independent files under /static/ are cached
  // (stale-while-revalidate). EVERYTHING else (pages, /api/*, results,
  // notes, PDFs, teacher panel) goes straight to the network and is never
  // stored, so one student's data can never be shown to the next person who
  // uses the same device, or after logout. (v6 cached every page - the v7
  // activate step above deletes that old cache.)
  if (!url.pathname.startsWith('/static/')) return;

  event.respondWith(
    caches.match(event.request).then((cached) => {
      const networked = fetch(event.request).then((response) => {
        if (response && response.status === 200 && response.type === 'basic') {
          const clone = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
        }
        return response;
      }).catch(() => cached);
      return cached || networked;
    })
  );
});
