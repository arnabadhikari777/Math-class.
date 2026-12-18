const CACHE_NAME = 'unpredictable-class-v15';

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
  event.waitUntil(self.registration.showNotification(String(data.title || 'Unpredictable Class'), options));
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
