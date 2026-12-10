/**
 * 资源获取层：
 *  1. 以 URL 为键的内存缓存，视口平移回到已取瓦片时直接命中，绝不重新整份拉取；
 *  2. 同键并发请求合并（inflight Promise），避免同一瓦片被重复发出；
 *  3. 测量阶段以 _phase 查询参数透传，服务端据此归类首屏/平移字节，且不触发 CORS 预检。
 */

let phase = 'boot';

export function setPhase(next: string): void {
  phase = next;
}

const cache = new Map<string, unknown>();
const inflight = new Map<string, Promise<unknown>>();

async function fetchJson<T>(url: string): Promise<T> {
  const hit = cache.get(url) as T | undefined;
  if (hit !== undefined) return hit;
  const pending = inflight.get(url) as Promise<T> | undefined;
  if (pending) return pending;

  // 测量阶段用查询参数传递，避免自定义头触发 CORS 预检（弱网下省掉一次往返）。
  const separator = url.includes('?') ? '&' : '?';
  const measuredUrl = `${url}${separator}_phase=${encodeURIComponent(phase)}`;

  const promise = fetch(measuredUrl, {
    headers: { Accept: 'application/json' },
    credentials: 'omit',
  }).then(async (res) => {
    if (!res.ok) throw new Error(`fetch failed ${res.status}: ${url}`);
    const data = (await res.json()) as T;
    cache.set(url, data);
    inflight.delete(url);
    return data;
  }).catch((err) => {
    inflight.delete(url);
    throw err;
  });

  inflight.set(url, promise);
  return promise;
}

export function getTile<T>(url: string): Promise<T> {
  return fetchJson<T>(url);
}

export function getStatus<T>(url: string): Promise<T> {
  return fetchJson<T>(url);
}

export function getManifest<T>(url: string): Promise<T> {
  return fetchJson<T>(url);
}
