import type { AuditLedger } from "./audit";

export interface IconResult {
  url: string;
  ok: boolean;
  svg: string | null;
  status: number | null;
}

const FALLBACK_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" class="icon-fallback-svg" aria-hidden="true">' +
  '<rect x="2.5" y="2.5" width="19" height="19" rx="4" fill="#fdecea" stroke="#c0392b" stroke-width="1.6" stroke-dasharray="3 2"/>' +
  '<path d="M12 7v6" stroke="#c0392b" stroke-width="2.2" stroke-linecap="round"/>' +
  '<circle cx="12" cy="16.6" r="1.3" fill="#c0392b"/></svg>';

export function fallbackIconMarkup(): string {
  return FALLBACK_SVG;
}

/**
 * 图标资源加载器：每个 URL 在会话内只发起一次请求（成功或失败都缓存结果），
 * 解析到内联 SVG 后注入 DOM，避免 <img> 异步解码造成的布局跳动，
 * 也保证同一已访问分区的图标资源不会重复请求。
 */
export class IconLoader {
  private readonly cache = new Map<string, Promise<IconResult>>();

  constructor(private readonly audit: AuditLedger, private readonly baseUrl: string = "/") {}

  resolveUrl(ref: string): string {
    if (ref.startsWith("http://") || ref.startsWith("https://") || ref.startsWith("data:")) return ref;
    const clean = ref.replace(/^\//, "");
    return this.baseUrl + clean;
  }

  load(ref: string): Promise<IconResult> {
    const url = this.resolveUrl(ref);
    const cached = this.cache.get(url);
    if (cached) return cached;
    const promise = this.fetchIcon(url);
    this.cache.set(url, promise);
    return promise;
  }

  async loadMany(refs: string[]): Promise<Map<string, IconResult>> {
    const unique = [...new Set(refs)];
    const results = await Promise.all(unique.map(async (ref) => [ref, await this.load(ref)] as const));
    return new Map(results);
  }

  hasCached(url: string): boolean {
    return this.cache.has(this.resolveUrl(url));
  }

  private async fetchIcon(url: string): Promise<IconResult> {
    const startedAt = performance.now();
    let status: number | null = null;
    try {
      const response = await fetch(url, { method: "GET", cache: "default" });
      status = response.status;
      if (!response.ok) {
        this.audit.recordResource({
          url,
          category: "icon",
          initiator: "fetch",
          startedAt,
          endedAt: performance.now(),
          durationMs: performance.now() - startedAt,
          bytes: 0,
          status,
          ok: false
        });
        return { url, ok: false, svg: null, status };
      }
      const svg = await response.text();
      this.audit.recordResource({
        url,
        category: "icon",
        initiator: "fetch",
        startedAt,
        endedAt: performance.now(),
        durationMs: performance.now() - startedAt,
        bytes: new TextEncoder().encode(svg).length,
        status,
        ok: true
      });
      return { url, ok: true, svg, status };
    } catch (error) {
      this.audit.recordResource({
        url,
        category: "icon",
        initiator: "fetch",
        startedAt,
        endedAt: performance.now(),
        durationMs: performance.now() - startedAt,
        bytes: 0,
        status,
        ok: false
      });
      return { url, ok: false, svg: null, status: null };
    }
  }
}
