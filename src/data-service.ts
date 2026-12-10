import type { DetailCacheEntry, LoadOutcome, MaterialDetail } from './types';

const CACHE_LIMIT = 8;
const REQUEST_TIMEOUT_MS = 6500;
const RETRY_DELAYS_MS = [180, 540];
const DETAIL_CACHE_NAME = 'gsb-detail-v1';

interface RevisionPayload {
  revision?: string;
}

interface ProbeResult {
  ok: boolean;
  status: number;
  etag: string | null;
  lastModified: string | null;
  remoteRevision: string | null;
  changed: boolean;
  reliable: boolean;
  missing: boolean;
}

export interface UpdateNotice {
  kind: 'update' | 'missing';
  remoteRevision: string | null;
}

interface InflightLoad {
  promise: Promise<LoadOutcome>;
  listeners: Set<(notice: UpdateNotice) => void>;
}

const detailCache = new Map<string, DetailCacheEntry>();
const inflight = new Map<string, InflightLoad>();
let requestSequence = 0;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

async function fetchWithTimeout(url: string, init: RequestInit = {}): Promise<Response> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } finally {
    window.clearTimeout(timer);
  }
}

async function fetchJsonWithRetry<T>(
  url: string,
): Promise<{ payload: T; response: Response; raw: string }> {
  let lastError: unknown = null;
  for (let attempt = 0; attempt <= RETRY_DELAYS_MS.length; attempt += 1) {
    try {
      const response = await fetchWithTimeout(url, { cache: 'no-store', credentials: 'same-origin' });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const raw = await response.text();
      const payload = JSON.parse(raw) as T;
      return { payload, response, raw };
    } catch (error) {
      lastError = error;
      if (attempt < RETRY_DELAYS_MS.length) await sleep(RETRY_DELAYS_MS[attempt]);
    }
  }
  throw lastError instanceof Error ? lastError : new Error('资料请求失败');
}

async function fetchRevision(id: string): Promise<string | null> {
  try {
    const { payload } = await fetchJsonWithRetry<RevisionPayload>(
      `/data/revisions/${encodeURIComponent(id)}.json?_=${Date.now()}-${requestSequence++}`,
    );
    return typeof payload.revision === 'string' ? payload.revision : null;
  } catch {
    return null;
  }
}

async function probeDetail(id: string, entry: DetailCacheEntry): Promise<ProbeResult> {
  try {
    const response = await fetchWithTimeout(
      `/data/materials/${encodeURIComponent(id)}.json?rev=${encodeURIComponent(entry.revision)}&_=${Date.now()}`,
      { method: 'HEAD', cache: 'no-store', credentials: 'same-origin' },
    );
    const etag = response.headers.get('etag');
    const lastModified = response.headers.get('last-modified');
    const remoteRevision = response.headers.get('x-data-revision');
    const missing = response.status === 404 || response.status === 410;
    const comparable = Boolean(
      (etag && entry.etag) ||
        (lastModified && entry.lastModified) ||
        (remoteRevision && entry.revision),
    );
    const reliable = comparable || missing;
    let changed = missing;
    if (remoteRevision && remoteRevision !== entry.revision) changed = true;
    if (etag && entry.etag && etag !== entry.etag) changed = true;
    if (lastModified && entry.lastModified && lastModified !== entry.lastModified) changed = true;
    return {
      ok: response.ok || response.status === 304,
      status: response.status,
      etag,
      lastModified,
      remoteRevision,
      changed,
      reliable,
      missing,
    };
  } catch {
    return {
      ok: false,
      status: 0,
      etag: null,
      lastModified: null,
      remoteRevision: null,
      changed: false,
      reliable: false,
      missing: false,
    };
  }
}

async function fetchDetail(id: string, revision: string | null): Promise<DetailCacheEntry> {
  const revisionQuery = revision ? `rev=${encodeURIComponent(revision)}&` : '';
  const { payload, response, raw } = await fetchJsonWithRetry<MaterialDetail>(
    `/data/materials/${encodeURIComponent(id)}.json?${revisionQuery}_=${Date.now()}-${requestSequence++}`,
  );
  if (!payload || payload.id !== id || !Array.isArray(payload.specRows)) {
    throw new Error('资料格式不完整');
  }
  const entry: DetailCacheEntry = {
    data: payload,
    revision: response.headers.get('x-data-revision') ?? revision ?? payload.revision,
    etag: response.headers.get('etag'),
    lastModified: response.headers.get('last-modified'),
    fetchedAt: Date.now(),
    source: 'new',
    verified: true,
  };
  await persistDetailCache(id, entry, raw);
  return entry;
}

async function persistDetailCache(id: string, entry: DetailCacheEntry, raw: string): Promise<void> {
  if (typeof caches === 'undefined') return;
  try {
    const cache = await caches.open(DETAIL_CACHE_NAME);
    const headers: Record<string, string> = {
      'Content-Type': 'application/json; charset=utf-8',
      'X-Data-Revision': entry.revision,
    };
    if (entry.etag) headers.ETag = entry.etag;
    if (entry.lastModified) headers['Last-Modified'] = entry.lastModified;
    await cache.put(
      `/__gsb_detail_cache__/${encodeURIComponent(id)}.json`,
      new Response(raw, { status: 200, headers }),
    );
  } catch {
    // Cache Storage is optional; the in-memory entry remains usable.
  }
}

async function readPersistedDetail(id: string): Promise<DetailCacheEntry | null> {
  if (typeof caches === 'undefined') return null;
  try {
    const cache = await caches.open(DETAIL_CACHE_NAME);
    const response = await cache.match(`/__gsb_detail_cache__/${encodeURIComponent(id)}.json`);
    if (!response) return null;
    const payload = (await response.json()) as MaterialDetail;
    if (!payload || payload.id !== id || !Array.isArray(payload.specRows)) return null;
    return {
      data: payload,
      revision: response.headers.get('x-data-revision') ?? payload.revision,
      etag: response.headers.get('etag'),
      lastModified: response.headers.get('last-modified'),
      fetchedAt: Date.now(),
      source: 'reuse',
      verified: false,
    };
  } catch {
    return null;
  }
}

function touch(id: string): void {
  const entry = detailCache.get(id);
  if (!entry) return;
  detailCache.delete(id);
  detailCache.set(id, entry);
}

function remember(id: string, entry: DetailCacheEntry): void {
  detailCache.delete(id);
  detailCache.set(id, entry);
  while (detailCache.size > CACHE_LIMIT) {
    const oldest = detailCache.keys().next().value;
    if (typeof oldest === 'string') detailCache.delete(oldest);
  }
}

export function getCachedDetail(id: string): DetailCacheEntry | null {
  const entry = detailCache.get(id);
  if (entry) touch(id);
  return entry ?? null;
}

export function getCachedDetails(): Map<string, DetailCacheEntry> {
  return detailCache;
}

export async function loadMaterial(
  id: string,
  onNotice?: (notice: UpdateNotice) => void,
): Promise<LoadOutcome> {
  const running = inflight.get(id);
  if (running) {
    if (onNotice) running.listeners.add(onNotice);
    return running.promise;
  }
  const listeners = new Set<(notice: UpdateNotice) => void>();
  if (onNotice) listeners.add(onNotice);
  const promise = resolveMaterial(id, (notice) => {
    for (const listener of listeners) listener(notice);
  }).finally(() => inflight.delete(id));
  inflight.set(id, { promise, listeners });
  return promise;
}

async function resolveMaterial(
  id: string,
  notify: (notice: UpdateNotice) => void,
): Promise<LoadOutcome> {
  let cached = getCachedDetail(id);
  if (!cached) {
    cached = await readPersistedDetail(id);
    if (cached) remember(id, cached);
  }
  if (!cached) {
    try {
      const fresh = await fetchDetail(id, null);
      remember(id, fresh);
      return {
        entry: fresh,
        chunkState: 'new',
        remoteRevision: fresh.revision,
        knownUpdate: false,
        verified: true,
        error: null,
      };
    } catch (error) {
      return {
        entry: null,
        chunkState: 'error',
        remoteRevision: null,
        knownUpdate: false,
        verified: false,
        error: error instanceof Error ? error.message : '资料请求失败',
      };
    }
  }

  const probe = await probeDetail(id, cached);
  let remoteRevision = probe.remoteRevision;
  if (!probe.reliable) {
    remoteRevision = await fetchRevision(id);
  }
  const revisionChanged = remoteRevision !== null && remoteRevision !== cached.revision;
  const knownMissing = probe.missing;
  const knownUpdate = revisionChanged || probe.changed || knownMissing;
  const verified = remoteRevision === cached.revision || (probe.ok && probe.reliable);

  if (!knownUpdate) {
    cached.source = 'reuse';
    cached.verified = verified;
    cached.fetchedAt = Date.now();
    remember(id, cached);
    return {
      entry: cached,
      chunkState: verified ? 'reuse' : 'reuse',
      remoteRevision,
      knownUpdate: false,
      verified,
      error: null,
    };
  }

  const targetRevision = remoteRevision ?? probe.etag ?? `${Date.now()}`;
  notify({
    kind: knownMissing ? 'missing' : 'update',
    remoteRevision,
  });
  try {
    const fresh = await fetchDetail(id, targetRevision);
    fresh.verified = true;
    remember(id, fresh);
    return {
      entry: fresh,
      chunkState: 'new',
      remoteRevision,
      knownUpdate: true,
      verified: true,
      error: null,
    };
  } catch (error) {
    return {
      entry: cached,
      chunkState: knownMissing ? 'missing' : 'stale',
      remoteRevision,
      knownUpdate: true,
      verified: false,
      error: error instanceof Error ? error.message : '新版本资料获取失败',
    };
  }
}

export function clearDetailCache(): void {
  detailCache.clear();
  inflight.clear();
}

export async function isLocallyCached(url: string): Promise<boolean> {
  if (typeof caches === 'undefined') return false;
  try {
    const response = await caches.match(url, { ignoreSearch: false });
    return Boolean(response);
  } catch {
    return false;
  }
}

export async function precacheImages(urls: string[]): Promise<void> {
  if (!('serviceWorker' in navigator)) return;
  try {
    const registration = await navigator.serviceWorker.ready;
    const worker = registration.active ?? registration.waiting ?? registration.installing;
    worker?.postMessage({ type: 'CACHE_URLS', urls: [...new Set(urls)] });
  } catch {
    // The page works without a service worker; browser HTTP cache remains the fallback.
  }
}
