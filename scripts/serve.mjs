import { createServer } from 'node:http';
import { createReadStream, existsSync, statSync } from 'node:fs';
import { mkdirSync, readFileSync } from 'node:fs';
import { extname, join, normalize, resolve } from 'node:path';
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..');
const requestedRoot = process.argv[2] ?? 'dist';
const PORT = Number(process.argv[3] ?? process.env.PORT ?? 4173);
const DIST_ROOT = resolve(ROOT, requestedRoot);

const MIME = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml; charset=utf-8'],
  ['.png', 'image/png'],
  ['.jpg', 'image/jpeg'],
  ['.jpeg', 'image/jpeg'],
  ['.webp', 'image/webp'],
  ['.ico', 'image/x-icon'],
  ['.ttc', 'font/collection'],
  ['.woff2', 'font/woff2'],
  ['.txt', 'text/plain; charset=utf-8'],
]);

const COMPRESSIBLE = new Set(['.html', '.js', '.mjs', '.css', '.json', '.svg', '.txt']);
const compressionCache = new Map();

function safePath(pathname) {
  const decoded = decodeURIComponent(pathname.split('?')[0]);
  const normalized = normalize(decoded).replace(/^(\.\.[/\\])+/, '');
  const target = resolve(DIST_ROOT, `.${normalized}`);
  if (target !== DIST_ROOT && !target.startsWith(`${DIST_ROOT}${join('/')}`) && !target.startsWith(`${DIST_ROOT}/`)) {
    return null;
  }
  return target;
}

function sendFile(response, filePath, request) {
  let target = filePath;
  if (existsSync(target) && statSync(target).isDirectory()) {
    target = join(target, 'index.html');
  }
  if (!existsSync(target) || !statSync(target).isFile()) {
    response.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    response.end('Not found');
    return;
  }

  const extension = extname(target).toLowerCase();
  const contentType = MIME.get(extension) ?? 'application/octet-stream';
  const acceptEncoding = String(request.headers['accept-encoding'] ?? '');
  const canCompress = COMPRESSIBLE.has(extension) && acceptEncoding.includes('gzip');
  const cacheKey = `${target}:${statSync(target).mtimeMs}`;

  if (canCompress) {
    let payload = compressionCache.get(cacheKey);
    if (!payload) {
      payload = gzipSync(readFileSync(target), { level: 6 });
      if (compressionCache.size > 240) compressionCache.clear();
      compressionCache.set(cacheKey, payload);
    }
    response.writeHead(200, {
      'Content-Type': contentType,
      'Content-Encoding': 'gzip',
      'Vary': 'Accept-Encoding',
      'Content-Length': payload.length,
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
    });
    response.end(payload);
    return;
  }

  response.writeHead(200, {
    'Content-Type': contentType,
    'Content-Length': statSync(target).size,
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'Vary': 'Accept-Encoding',
  });
  createReadStream(target).on('error', () => {
    if (!response.headersSent) response.writeHead(500);
    response.end('Internal server error');
  }).pipe(response);
}

if (!existsSync(DIST_ROOT)) {
  mkdirSync(DIST_ROOT, { recursive: true });
}

const server = createServer((request, response) => {
  if (request.method !== 'GET' && request.method !== 'HEAD') {
    response.writeHead(405, { Allow: 'GET, HEAD' });
    response.end('Method not allowed');
    return;
  }
  const target = safePath(request.url ?? '/');
  if (!target) {
    response.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8' });
    response.end('Bad request');
    return;
  }
  sendFile(response, target, request);
});

server.listen(PORT, '127.0.0.1', () => {
  const address = server.address();
  const actualPort = typeof address === 'object' && address ? address.port : PORT;
  console.log(`SERVE_READY http://127.0.0.1:${actualPort}/`);
  console.log(`[serve] root=${DIST_ROOT}`);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => server.close(() => process.exit(0)));
}
