import { existsSync, readFileSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import { extname, join, normalize, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(fileURLToPath(new URL('..', import.meta.url)), 'dist');
const host = process.env.HOST ?? '127.0.0.1';
const port = Number(process.env.PORT ?? 4197);
const PUBLIC_PREFIXES = ['/assets/', '/data/', '/'];
const DENIED = [
  /^\/data\/oracle(?:\/|$)/i,
  /^\/src(?:\/|$)/i,
  /^\/scripts(?:\/|$)/i,
  /^\/artifacts(?:\/|$)/i,
  /^\/node_modules(?:\/|$)/i,
  /^\/\.git(?:\/|$)/i,
  /\.map$/i,
  /\.ts$/i,
  /\.tsx$/i,
];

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
  ['.gif', 'image/gif'],
  ['.woff', 'font/woff'],
  ['.woff2', 'font/woff2'],
  ['.ico', 'image/x-icon'],
]);

function safePath(urlPath) {
  const decoded = decodeURIComponent(urlPath.split('?')[0]);
  const normalized = normalize(decoded).replace(/\\/g, '/');
  if (normalized.includes('\0')) return null;
  if (DENIED.some((pattern) => pattern.test(normalized))) return null;
  if (!PUBLIC_PREFIXES.some((prefix) => normalized === '/' || normalized.startsWith(prefix))) return null;
  const candidate = resolve(join(root, normalized === '/' ? 'index.html' : normalized.slice(1)));
  if (!candidate.startsWith(root + sep) && candidate !== root) return null;
  return candidate;
}

const server = createServer((request, response) => {
  try {
    const url = request.url ?? '/';
    const target = safePath(url);
    if (!target || !existsSync(target) || !statSync(target).isFile()) {
      response.writeHead(404, {
        'content-type': 'text/plain; charset=utf-8',
        'cache-control': 'no-store',
        'x-content-type-options': 'nosniff',
      });
      response.end('404');
      return;
    }
    const extension = extname(target).toLowerCase();
    response.writeHead(200, {
      'content-type': MIME.get(extension) ?? 'application/octet-stream',
      'cache-control': 'no-store',
      'x-content-type-options': 'nosniff',
      'referrer-policy': 'no-referrer',
      'content-security-policy': "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    });
    response.end(readFileSync(target));
  } catch {
    if (!response.headersSent) response.writeHead(500, { 'content-type': 'text/plain; charset=utf-8' });
    response.end('500');
  }
});

server.on('clientError', (_error, socket) => {
  socket.end('HTTP/1.1 400 Bad Request\r\n\r\n');
});

server.listen(port, host, () => {
  console.log(`[serve] http://${host}:${port}/ -> ${root}`);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => server.close(() => process.exit(0)));
}
