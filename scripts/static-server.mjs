// 仅托管构建产物目录的本地静态服务器：
//  - 路径穿越保护；
//  - 文本资源 gzip（按文件缓存压缩结果）；
//  - 不设置 X-Powered-By / Server 等可反推技术栈的响应头；
//  - 未知路径返回 404（不做 SPA fallback，路由全部使用 hash）。

import { createServer } from 'node:http';
import { stat } from 'node:fs/promises';
import { createReadStream, existsSync, readFileSync, statSync } from 'node:fs';
import { dirname, extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';

const __dirname = dirname(fileURLToPath(import.meta.url));
const DEFAULT_ROOT = resolve(__dirname, '..', 'dist');

const CONTENT_TYPES = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.png', 'image/png'],
  ['.jpg', 'image/jpeg'],
  ['.jpeg', 'image/jpeg'],
  ['.gif', 'image/gif'],
  ['.webp', 'image/webp'],
  ['.ico', 'image/x-icon'],
  ['.woff2', 'font/woff2'],
  ['.woff', 'font/woff'],
  ['.map', 'application/json; charset=utf-8'],
  ['.txt', 'text/plain; charset=utf-8'],
]);

const GZIP_TYPES = new Set(['.html', '.js', '.mjs', '.css', '.json', '.svg', '.map', '.txt']);
const gzipCache = new Map();

export function startStaticServer(rootDir = DEFAULT_ROOT, port = 0, host = '127.0.0.1') {
  const root = resolve(rootDir);
  const server = createServer(async (request, response) => {
    try {
      const requestUrl = new URL(request.url ?? '/', `http://${request.headers.host ?? 'localhost'}`);
      let pathname = decodeURIComponent(requestUrl.pathname);
      if (pathname === '/') pathname = '/index.html';
      const safePath = normalize(pathname).replace(/^(\.\.[/\\])+/, '');
      const filePath = join(root, safePath);
      if (!filePath.startsWith(root + '/') && filePath !== root) {
        response.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        response.end('403 Forbidden');
        return;
      }

      let fileStat;
      try {
        fileStat = await stat(filePath);
      } catch {
        response.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        response.end('404 Not Found');
        return;
      }
      if (fileStat.isDirectory()) {
        const indexPath = join(filePath, 'index.html');
        if (existsSync(indexPath)) {
          void serveFile(indexPath, request, response);
          return;
        }
        response.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        response.end('404 Not Found');
        return;
      }
      void serveFile(filePath, request, response);
    } catch (error) {
      response.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      response.end(`500 Internal Server Error: ${String(error)}`);
    }
  });

  return new Promise((resolvePromise, reject) => {
    server.on('error', reject);
    server.listen(port, host, () => {
      const address = server.address();
      const actualPort = typeof address === 'object' && address ? address.port : port;
      resolvePromise({
        server,
        port: actualPort,
        host,
        root,
        url: `http://${host}:${actualPort}`,
        close: () => new Promise((closeResolve) => server.close(() => closeResolve())),
      });
    });
  });
}

async function serveFile(filePath, request, response) {
  const extension = extname(filePath).toLowerCase();
  const contentType = CONTENT_TYPES.get(extension) ?? 'application/octet-stream';
  const acceptEncoding = String(request.headers['accept-encoding'] ?? '');
  const useGzip = GZIP_TYPES.has(extension) && acceptEncoding.includes('gzip');

  response.setHeader('Content-Type', contentType);
  response.setHeader('X-Content-Type-Options', 'nosniff');
  response.setHeader('Cache-Control', 'no-store');
  response.setHeader('Referrer-Policy', 'no-referrer');
  response.setHeader('Content-Security-Policy', "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'");

  if (useGzip) {
    const cacheKey = `${filePath}:${statSync(filePath).mtimeMs}`;
    let compressed = gzipCache.get(cacheKey);
    if (!compressed) {
      compressed = gzipSync(readFileSync(filePath), { level: 6 });
      gzipCache.set(cacheKey, compressed);
    }
    response.setHeader('Content-Encoding', 'gzip');
    response.setHeader('Content-Length', String(compressed.length));
    if (request.method === 'HEAD') {
      response.end();
      return;
    }
    response.end(compressed);
    return;
  }

  const stream = createReadStream(filePath);
  stream.on('error', () => {
    if (!response.headersSent) response.writeHead(404);
    response.end();
  });
  if (request.method === 'HEAD') {
    response.on('headers', () => response.end());
  }
  stream.pipe(response);
}

const isMain = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const rootArg = process.argv[2] ?? DEFAULT_ROOT;
  const portArg = Number(process.argv[3] ?? 8123);
  startStaticServer(rootArg, portArg).then((instance) => {
    console.log(`static server serving ${instance.root} at ${instance.url}`);
    const shutdown = async () => {
      await instance.close();
      process.exit(0);
    };
    process.on('SIGINT', shutdown);
    process.on('SIGTERM', shutdown);
  }).catch((error) => {
    console.error(error);
    process.exit(1);
  });
}
