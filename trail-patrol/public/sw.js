const CACHE_VERSION = 'trail-patrol-shell-v1';
const scopePath = new URL('./', self.location.href).pathname.replace(/\/$/, '');
const CACHE_NAME = `${CACHE_VERSION}${scopePath.replace(/[^a-zA-Z0-9_-]/g, '-') || '-root'}`;

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE_NAME);
    try {
      const manifestResponse = await fetch(new URL('./sw-manifest.json', self.location.href), { cache: 'no-store' });
      if (manifestResponse.ok) {
        const manifest = await manifestResponse.json();
        const urls = Array.isArray(manifest.urls) ? manifest.urls : [];
        await Promise.all(urls.map(async (url) => {
          try {
            await cache.add(new URL(url, self.location.href).toString());
          } catch {
            // 单个可选资源失败不应阻止地图与标注外壳离线安装。
          }
        }));
      }
      await cache.add(new URL('./index.html', self.location.href).toString());
    } finally {
      await self.skipWaiting();
    }
  })());
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((key) => key.startsWith(CACHE_VERSION) && key !== CACHE_NAME).map((key) => caches.delete(key)));
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET' || !request.url.startsWith(self.location.origin)) return;
  const url = new URL(request.url);
  if (url.pathname.includes('/@vite/') || url.pathname.includes('/node_modules/')) return;

  if (request.mode === 'navigate') {
    event.respondWith((async () => {
      try {
        const response = await fetch(request);
        const cache = await caches.open(CACHE_NAME);
        cache.put(request, response.clone()).catch(() => {});
        return response;
      } catch {
        const cache = await caches.open(CACHE_NAME);
        return (await cache.match(request, { ignoreSearch: true }))
          || (await cache.match(new URL('./index.html', self.location.href).toString()))
          || Response.error();
      }
    })());
    return;
  }

  event.respondWith((async () => {
    const cache = await caches.open(CACHE_NAME);
    const cached = await cache.match(request);
    if (cached) return cached;
    try {
      const response = await fetch(request);
      if (response.ok || response.type === 'opaque') {
        cache.put(request, response.clone()).catch(() => {});
      }
      return response;
    } catch {
      return Response.error();
    }
  })());
});
