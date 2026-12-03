/* SGI HRMS — Service Worker
 * Strategy:
 *  - App shell: cache-first for static assets (JS/CSS/images/fonts)
 *  - HTML navigations: network-first with cache fallback (offline page)
 *  - API calls (/api/*): network-only (always live data, no stale records)
 *  - Face-api models: cache-first (large; rarely change)
 */

const VERSION = 'sgi-hrms-v4';
const STATIC_CACHE = `${VERSION}-static`;
const SHELL_CACHE = `${VERSION}-shell`;
const MODEL_CACHE = `${VERSION}-models`;

// Pre-cache the app shell — request bypass-cache so we always get the latest on install
const SHELL_URLS = ['/', '/index.html', '/manifest.webmanifest'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) =>
      cache.addAll(SHELL_URLS.map((u) => new Request(u, { cache: 'reload' })))
    ).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((k) => !k.startsWith(VERSION))
          .map((k) => caches.delete(k))
      )
    ).then(() => self.clients.claim())
  );
});

// Allow the page to ask the SW to activate immediately (used after a new build is detected)
self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') self.skipWaiting();
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);

  // Never cache API calls — always go live
  if (url.pathname.startsWith('/api/')) {
    return; // let browser handle directly
  }

  // Face-api models: cache-first (heavy, rarely change).
  // Guard against ever caching/serving an HTML fallback page as a model file — that would
  // permanently break face registration & attendance on that device.
  if (url.pathname.startsWith('/models/')) {
    const isModelPayload = (res) => {
      if (!res || res.status !== 200) return false;
      const ct = (res.headers.get('content-type') || '').toLowerCase();
      return !ct.includes('text/html');
    };
    event.respondWith(
      caches.open(MODEL_CACHE).then(async (cache) => {
        const cached = await cache.match(req);
        if (isModelPayload(cached)) return cached;
        if (cached) await cache.delete(req);   // poisoned entry — drop it
        try {
          const res = await fetch(req, { cache: 'reload' });
          if (isModelPayload(res)) cache.put(req, res.clone());
          return res;
        } catch {
          return new Response('Network error', { status: 503 });
        }
      })
    );
    return;
  }

  // HTML navigations: network-first, fallback to cached shell
  if (req.mode === 'navigate' || (req.headers.get('accept') || '').includes('text/html')) {
    event.respondWith(
      fetch(req).then((res) => {
        const copy = res.clone();
        caches.open(SHELL_CACHE).then((cache) => cache.put('/', copy));
        return res;
      }).catch(async () => {
        const cached = await caches.match('/') || await caches.match('/index.html');
        return cached || new Response('Offline', { status: 503 });
      })
    );
    return;
  }

  // Same-origin static assets: cache-first
  if (url.origin === self.location.origin) {
    event.respondWith(
      caches.open(STATIC_CACHE).then(async (cache) => {
        const cached = await cache.match(req);
        if (cached) return cached;
        try {
          const res = await fetch(req);
          if (res && res.status === 200 && res.type === 'basic') cache.put(req, res.clone());
          return res;
        } catch {
          return cached || new Response('Network error', { status: 503 });
        }
      })
    );
  }
});
