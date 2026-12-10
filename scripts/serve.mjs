import { createHash } from 'node:crypto';
import { readFile, stat } from 'node:fs/promises';
import { createServer } from 'node:http';
import { dirname, extname, join, normalize, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';

const scriptDir = dirname(fileURLToPath(import.meta.url));
const root = resolve(join(scriptDir, '..'));
const distRoot = join(root, 'dist');
const port = Number(process.env.PORT ?? 4199);
const host = '127.0.0.1';

const MIME = new Map([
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
  ['.txt', 'text/plain; charset=utf-8'],
]);

const COMPRESSIBLE = new Set(['.html', '.js', '.mjs', '.css', '.json', '.svg', '.txt']);

function cacheControlFor(pathname) {
  if (pathname === '/index.html' || pathname === '/') return 'no-cache';
  if (pathname.startsWith('/assets/')) return 'public, max-age=31536000, immutable';
  if (pathname.startsWith('/legend/') || pathname.startsWith('/data/')) return 'no-cache';
  return 'public, max-age=300';
}

function resolveDistFile(pathname) {
  const decoded = decodeURIComponent(pathname.split('?')[0] ?? '/');
  const requested = decoded === '/' ? '/index.html' : decoded;
  const safe = normalize(requested).replace(/^(\.\.[/\\])+/, '');
  const absolute = join(distRoot, safe);
  if (absolute !== distRoot && !absolute.startsWith(`${distRoot}${sep}`)) return null;
  return absolute;
}

const server = createServer(async (request, response) => {
  const requestUrl = new URL(request.url ?? '/', `http://${host}`);
  if (requestUrl.pathname === '/__gsb/health') {
    response.writeHead(200, { 'content-type': 'text/plain; charset=utf-8' });
    response.end('ok\n');
    return;
  }

  const requestedPath = requestUrl.pathname;
  let filePath = resolveDistFile(requestedPath);
  if (!filePath) {
    response.writeHead(403, { 'content-type': 'text/plain; charset=utf-8' });
    response.end('forbidden\n');
    return;
  }

  let isSpaFallback = false;
  try {
    const info = await stat(filePath);
    if (info.isDirectory()) {
      const directoryIndex = join(filePath, 'index.html');
      try {
        await stat(directoryIndex);
        filePath = directoryIndex;
      } catch {
        filePath = join(distRoot, 'index.html');
        isSpaFallback = true;
      }
    }
  } catch {
    filePath = join(distRoot, 'index.html');
    isSpaFallback = true;
  }

  let body;
  try {
    body = await readFile(filePath);
  } catch {
    if (extname(requestedPath) && requestedPath !== '/index.html') {
      response.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' });
      response.end('not found\n');
      return;
    }
    body = await readFile(join(distRoot, 'index.html'));
    filePath = join(distRoot, 'index.html');
    isSpaFallback = true;
  }

  const etag = `"${createHash('sha256').update(body).digest('hex')}"`;
  const noneMatch = request.headers['if-none-match'];
  if (noneMatch === etag || (typeof noneMatch === 'string' && noneMatch.split(',').map((value) => value.trim()).includes(etag))) {
    response.writeHead(304, {
      ETag: etag,
      'Cache-Control': cacheControlFor(requestUrl.pathname),
      Vary: 'Accept-Encoding',
    });
    response.end();
    return;
  }

  const ext = extname(filePath).toLowerCase();
  const isHtmlEntry = ext === '.html';
  const headers = {
    'Content-Type': MIME.get(ext) ?? 'application/octet-stream',
    'Cache-Control': isHtmlEntry ? 'no-cache' : cacheControlFor(requestUrl.pathname),
    ETag: etag,
    'Last-Modified': new Date((await stat(filePath)).mtimeMs).toUTCString(),
    'X-Content-Type-Options': 'nosniff',
    Vary: 'Accept-Encoding',
  };

  let output = body;
  const acceptsGzip = /\bgzip\b/.test(request.headers['accept-encoding'] ?? '');
  if (COMPRESSIBLE.has(ext) && body.length > 1024 && acceptsGzip) {
    output = gzipSync(body);
    headers['Content-Encoding'] = 'gzip';
  }
  headers['Content-Length'] = String(output.length);

  response.writeHead(200, headers);
  if (request.method === 'HEAD') response.end();
  else response.end(output);
});

server.listen(port, host, () => {
  console.log(`[serve] GSB profile workbench: http://${host}:${port}/ (dist=${distRoot})`);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => server.close(() => process.exit(0)));
}
