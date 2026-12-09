#!/usr/bin/env node
// 巡检控制台本地静态服务：
// - 仅托管构建产物目录（默认 dist），不提供目录列表、不暴露源码/映射文件；
// - 正确 MIME 与 nosniff，文本资源按需 gzip；
// - 不发送 Server / SourceMap 等可推断实现的响应头。
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { createReadStream } from 'node:fs';
import { extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';
import zlib from 'node:zlib';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT_ARG = process.argv[2] ?? 'dist';
const PORT_ARG = Number(process.argv[3] ?? 8179);
const ROOT = resolve(HERE, '..', ROOT_ARG);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.htm': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.pdf': 'application/pdf',
  '.txt': 'text/plain; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
};

const COMPRESSIBLE = new Set(['.html', '.js', '.mjs', '.css', '.json', '.svg', '.txt']);

function sendNotFound(res) {
  const body = Buffer.from('Not Found\n', 'utf8');
  res.writeHead(404, {
    'Content-Type': 'text/plain; charset=utf-8',
    'Content-Length': body.length,
    'X-Content-Type-Options': 'nosniff',
  });
  res.end(body);
}

async function resolvePath(urlPathname) {
  let pathname = decodeURIComponent(urlPathname.split('?')[0]);
  if (pathname === '/') pathname = '/index.html';
  const absolute = normalize(join(ROOT, pathname));
  if (!absolute.startsWith(ROOT + '/') && absolute !== ROOT) return null;
  try {
    const info = await stat(absolute);
    if (info.isDirectory()) {
      const index = join(absolute, 'index.html');
      const indexInfo = await stat(index).catch(() => null);
      if (indexInfo?.isFile()) return index;
      return null; // 不提供目录列表
    }
    if (info.isFile()) return absolute;
  } catch {
    return null;
  }
  return null;
}

const server = createServer(async (req, res) => {
  try {
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      res.writeHead(405, { 'Allow': 'GET, HEAD', 'X-Content-Type-Options': 'nosniff' });
      res.end('Method Not Allowed\n');
      return;
    }
    const file = await resolvePath(req.url ?? '/');
    if (!file) {
      sendNotFound(res);
      return;
    }
    const ext = extname(file).toLowerCase();
    const contentType = MIME[ext] ?? 'application/octet-stream';
    const isHashedAsset = file.includes(`${join('assets')}`) && ext !== '.html';
    const cacheControl = isHashedAsset
      ? 'public, max-age=31536000, immutable'
      : ext === '.html' || ext === '.json'
        ? 'no-cache'
        : 'public, max-age=3600';

    const acceptEncoding = String(req.headers['accept-encoding'] ?? '');
    const canGzip = COMPRESSIBLE.has(ext) && acceptEncoding.includes('gzip');

    if (req.method === 'HEAD') {
      const info = await stat(file);
      res.writeHead(200, {
        'Content-Type': contentType,
        'Content-Length': info.size,
        'Cache-Control': cacheControl,
        'X-Content-Type-Options': 'nosniff',
      });
      res.end();
      return;
    }

    if (canGzip) {
      const raw = await readFile(file);
      const compressed = zlib.gzipSync(raw, { level: 6 });
      res.writeHead(200, {
        'Content-Type': contentType,
        'Content-Length': compressed.length,
        'Content-Encoding': 'gzip',
        'Vary': 'Accept-Encoding',
        'Cache-Control': cacheControl,
        'X-Content-Type-Options': 'nosniff',
      });
      res.end(compressed);
      return;
    }

    res.writeHead(200, {
      'Content-Type': contentType,
      'Cache-Control': cacheControl,
      'X-Content-Type-Options': 'nosniff',
    });
    createReadStream(file).pipe(res);
  } catch (error) {
    console.error('[serve]', error instanceof Error ? error.message : error);
    if (!res.headersSent) sendNotFound(res);
  }
});

server.listen(PORT_ARG, '127.0.0.1', () => {
  const address = server.address();
  const port = typeof address === 'object' && address ? address.port : PORT_ARG;
  console.log(`SERVE_READY http://127.0.0.1:${port}/ root=${ROOT}`);
});

process.on('SIGTERM', () => server.close(() => process.exit(0)));
process.on('SIGINT', () => server.close(() => process.exit(0)));
