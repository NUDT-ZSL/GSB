const CACHE_NAME = 'gsb-static-v1';
const INDEX_KEY = '/__gsb_app_index__';

self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

function isDataRequest(url) {
  return url.pathname.startsWith('/data/') || url.pathname.startsWith('/__control/');
}

function isStaticAsset(url) {
  return (
    url.pathname.startsWith('/assets/') ||
    url.pathname.startsWith('/images/') ||
    /\.(?:js|css|svg|png|jpe?g|webp|avif|woff2?)$/i.test(url.pathname)
  );
}

async function cacheFirst(request) {
  const cache = await caches.open(CACHE_NAME);
  const cached = await cache.match(request);
  if (cached) {
    return cached;
  }
  const response = await fetch(request);
  if (response.ok && (response.type === 'basic' || response.type === 'default')) {
    await cache.put(request, response.clone());
  }
  return response;
}

async function navigationHandler(request) {
  const cache = await caches.open(CACHE_NAME);
  const cached = await cache.match(INDEX_KEY);
  const network = fetch(request)
    .then(async (response) => {
      if (response.ok) {
        await cache.put(INDEX_KEY, response.clone());
      }
      return response;
    })
    .catch(() => null);

  if (cached) {
    return cached;
  }
  const response = await network;
  return response || Response.error();
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin || isDataRequest(url)) return;

  if (request.mode === 'navigate') {
    event.respondWith(navigationHandler(request));
    return;
  }

  if (isStaticAsset(url)) {
    event.respondWith(cacheFirst(request));
  }
});

self.addEventListener('message', (event) => {
  const data = event.data;
  if (!data || data.type !== 'CACHE_URLS' || !Array.isArray(data.urls)) return;
  const urls = data.urls.filter((url) => typeof url === 'string').slice(0, 80);
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE_NAME);
      await Promise.all(
        urls.map(async (url) => {
          const absolute = new URL(url, self.location.origin).toString();
          const existing = await cache.match(absolute);
          if (existing) return;
          try {
            const response = await fetch(absolute, { cache: 'force-cache' });
            if (response.ok) await cache.put(absolute, response);
          } catch {
            // A missing optional image should not reject the whole warmup.
          }
        }),
      );
    })(),
  );
});
