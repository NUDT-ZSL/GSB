import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { dirname, extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const DIST = join(ROOT, 'dist');
const HOST = '127.0.0.1';
const PORT = Number(process.env.PORT ?? 4186);

const MIME = {
  '.html': 'text/html; charset=utf-8',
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
  '.woff2': 'font/woff2',
  '.txt': 'text/plain; charset=utf-8',
};

const COMPRESSIBLE = new Set(['.html', '.js', '.mjs', '.css', '.json', '.svg', '.txt']);

const CSP = [
  "default-src 'none'",
  "script-src 'self'",
  "style-src 'self'",
  "img-src 'self' data:",
  "font-src 'self' data:",
  "connect-src 'self'",
  "base-uri 'none'",
  "form-action 'none'",
  "object-src 'none'",
  "worker-src 'none'",
  "manifest-src 'self'",
].join('; ');

function sendBody(response, filePath, body, statusCode = 200, requestHeaders = {}) {
  const extension = extname(filePath).toLowerCase();
  const headers = {
    'Content-Type': MIME[extension] ?? 'application/octet-stream',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'X-Frame-Options': 'DENY',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=()',
    'Content-Security-Policy': CSP,
    'Cache-Control': filePath.includes(`${join('assets', '')}`)
      ? 'public, max-age=31536000, immutable'
      : 'no-cache',
    'Vary': 'Accept-Encoding',
  };

  let payload = body;
  if (COMPRESSIBLE.has(extension) && String(requestHeaders['accept-encoding'] ?? '').includes('gzip')) {
    payload = gzipSync(body, { level: 6 });
    headers['Content-Encoding'] = 'gzip';
    headers['Content-Length'] = String(payload.length);
  } else {
    headers['Content-Length'] = String(body.length);
  }

  response.writeHead(statusCode, headers);
  response.end(payload);
}

async function serveFile(request, response, filePath, statusCode = 200) {
  try {
    const body = await readFile(filePath);
    sendBody(response, filePath, body, statusCode, request.headers);
  } catch {
    response.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
    response.end('internal read error');
  }
}

const server = createServer(async (request, response) => {
  try {
    const requestUrl = new URL(request.url ?? '/', `http://${HOST}`);
    let pathname = decodeURIComponent(requestUrl.pathname);
    if (pathname === '/') pathname = '/index.html';

    const safePath = normalize(pathname).replace(/^(\.\.[/\\])+/, '');
    let filePath = join(DIST, safePath);
    if (!filePath.startsWith(DIST)) {
      response.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      response.end('forbidden');
      return;
    }

    let info;
    try {
      info = await stat(filePath);
    } catch {
      filePath = join(DIST, 'index.html');
      info = await stat(filePath);
    }

    if (info.isDirectory()) filePath = join(filePath, 'index.html');
    await serveFile(request, response, filePath, 200);
  } catch (error) {
    response.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    response.end(error instanceof Error ? error.message : 'not found');
  }
});

server.listen(PORT, HOST, () => {
  if (!existsSync(join(DIST, 'index.html'))) {
    console.error('[serve] dist/index.html 不存在，请先运行 npm run build');
    process.exit(1);
  }
  const address = server.address();
  const actualPort = typeof address === 'object' && address ? address.port : PORT;
  console.log(`[serve] math workbook published build at http://${HOST}:${actualPort}/`);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => server.close(() => process.exit(0)));
}
