import type { Asset } from "./types";

const FALLBACK_LIMIT = 32;

function cacheable(response: Response, blob: Blob): Response {
  const headers = new Headers();
  const contentType = response.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);
  headers.set("content-length", String(blob.size));
  return new Response(blob, { status: 200, headers });
}

export class AssetStore {
  private readonly cacheName: string;
  private cachePromise: Promise<Cache> | null = null;
  private readonly inflight = new Map<string, Promise<Asset>>();
  private readonly fallback = new Map<string, Blob>();
  private cleanupPromise: Promise<void> | null = null;

  readonly stats = {
    networkBytes: 0,
    cacheHits: 0,
    networkFetches: 0
  };

  constructor(dataset: string, version: string) {
    this.cacheName = `exhibit-assets-${dataset}-${version}`;
  }

  private getCache(): Promise<Cache> {
    if (!("caches" in globalThis)) {
      return Promise.reject(new Error("Cache Storage is unavailable"));
    }
    this.cachePromise ??= caches.open(this.cacheName);
    return this.cachePromise;
  }

  async start(): Promise<void> {
    if (!("caches" in globalThis)) return;
    this.cleanupPromise ??= (async () => {
      try {
        const keys = await caches.keys();
        await Promise.all(
          keys
            .filter((key) => key.startsWith("exhibit-assets-") && key !== this.cacheName)
            .map((key) => caches.delete(key))
        );
      } catch {
        // Caching is an optimization; the page remains usable without it.
      }
    })();
    await this.cleanupPromise;
  }

  async get(url: string): Promise<Asset> {
    const pending = this.inflight.get(url);
    if (pending) return pending;
    const request = this.read(url).finally(() => this.inflight.delete(url));
    this.inflight.set(url, request);
    return request;
  }

  private async read(url: string): Promise<Asset> {
    try {
      const cache = await this.getCache();
      const hit = await cache.match(url);
      if (hit) {
        const blob = await hit.blob();
        this.stats.cacheHits += 1;
        return { blob, fromCache: true, bytes: 0 };
      }
    } catch {
      const cached = this.fallback.get(url);
      if (cached) {
        this.stats.cacheHits += 1;
        return { blob: cached, fromCache: true, bytes: 0 };
      }
    }

    const response = await fetch(url, {
      cache: "no-store",
      credentials: "same-origin",
      headers: { Accept: "image/svg+xml,application/json;q=0.9,*/*;q=0.8" }
    });
    if (!response.ok) {
      throw new Error(`Asset request failed (${response.status}): ${url}`);
    }
    const blob = await response.blob();
    this.stats.networkFetches += 1;
    this.stats.networkBytes += blob.size;

    try {
      const cache = await this.getCache();
      await cache.put(url, cacheable(response, blob));
    } catch {
      this.fallback.set(url, blob);
      if (this.fallback.size > FALLBACK_LIMIT) {
        const oldest = this.fallback.keys().next().value;
        if (oldest) this.fallback.delete(oldest);
      }
    }
    return { blob, fromCache: false, bytes: blob.size };
  }
}
