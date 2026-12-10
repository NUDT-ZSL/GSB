import { gzipSync } from 'node:zlib';
import { existsSync, statSync } from 'node:fs';
import type { IncomingMessage, ServerResponse } from 'node:http';

export interface AccessRecord {
  origin: string;
  method: string;
  url: string;
  kind: 'tile' | 'font' | 'status' | 'manifest' | 'static' | 'other';
  status: number;
  // 实际写入套接字的响应体字节（压缩后），即浏览器实际收到的字节。
  wireBytes: number;
  // 资源未压缩字节，用于核对分片规模。
  rawBytes: number;
  encoding: 'gzip' | 'identity';
  phase: string;
  ts: number;
}

const MIME: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.woff2': 'font/woff2',
  '.svg': 'image/svg+xml',
};

export function mimeOf(path: string): string {
  const dot = path.lastIndexOf('.');
  return MIME[path.slice(dot)] ?? 'application/octet-stream';
}

export function shouldGzip(path: string, acceptEncoding: string | undefined): boolean {
  if (!acceptEncoding?.includes('gzip')) return false;
  return ['.html', '.js', '.css', '.json'].some((ext) => path.endsWith(ext));
}

/**
 * 统一响应出口：记录真实出网字节，静态与代理共用，
 * 保证“首屏传输字节”“分片字节”“重复取得字节”全部以同一口径计量。
 */
export function respond(args: {
  res: ServerResponse;
  req: IncomingMessage;
  status: number;
  body: Buffer;
  filePath?: string;
  contentType: string;
  immutable?: boolean;
  record: (rec: Omit<AccessRecord, 'ts'>) => void;
  origin: string;
  kind: AccessRecord['kind'];
  phase: string;
  urlOverride?: string;
}) {
  const { res, req, status, body, contentType, record, origin, kind, phase } = args;
  const useGzip = shouldGzip(args.filePath ?? '', req.headers['accept-encoding']);
  const headers: Record<string, string> = {
    'Content-Type': contentType,
    'Access-Control-Allow-Origin': '*',
    'Cache-Control': args.immutable
      ? 'public, max-age=86400, immutable'
      : 'public, max-age=0, must-revalidate',
    'X-Content-Type-Options': 'nosniff',
  };
  let payload = body;
  let encoding: AccessRecord['encoding'] = 'identity';
  if (useGzip) {
    payload = gzipSync(body, { level: 9 });
    headers['Content-Encoding'] = 'gzip';
    encoding = 'gzip';
  }
  headers['Content-Length'] = String(payload.length);
  res.writeHead(status, headers);
  res.end(payload);
  record({
    origin,
    method: req.method ?? 'GET',
    url: args.urlOverride ?? (req.url ?? '/'),
    kind,
    status,
    wireBytes: payload.length,
    rawBytes: body.length,
    encoding,
    phase,
  });
}

export function safeJoin(rootDir: string, urlPath: string): string | null {
  const clean = decodeURIComponent(urlPath.split('?')[0]);
  const joined = `${rootDir}${clean === '/' ? '/index.html' : clean}`;
  if (!joined.startsWith(rootDir)) return null;
  if (!existsSync(joined) || !statSync(joined).isFile()) return null;
  return joined;
}

