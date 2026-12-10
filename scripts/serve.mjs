import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { dirname, extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const DIST = join(ROOT, 'dist');
const PORT = Number(process.env.PORT ?? 4181);
const HOST = '127.0.0.1';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.csv': 'text/csv; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8',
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

function sendFile(response, filePath, statusCode = 200) {
  readFile(filePath)
    .then((body) => {
      const type = MIME[extname(filePath).toLowerCase()] ?? 'application/octet-stream';
      response.writeHead(statusCode, {
        'Content-Type': type,
        'X-Content-Type-Options': 'nosniff',
        'Referrer-Policy': 'no-referrer',
        'Cache-Control': filePath.includes(`${join('assets', '')}`) ? 'public, max-age=31536000, immutable' : 'no-cache',
      });
      response.end(body);
    })
    .catch(() => {
      response.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      response.end('internal read error');
    });
}

const server = createServer((request, response) => {
  const requestUrl = new URL(request.url ?? '/', `http://${HOST}`);
  let pathname = decodeURIComponent(requestUrl.pathname);
  if (pathname === '/') pathname = '/index.html';
  const safePath = normalize(pathname).replace(/^(\.\.[/\\])+/, '');
  let filePath = join(DIST, safePath);
  if (!filePath.startsWith(DIST)) {
    response.writeHead(403);
    response.end('forbidden');
    return;
  }
  if (!existsSync(filePath)) {
    filePath = join(DIST, 'index.html');
  }
  stat(filePath)
    .then((info) => {
      if (info.isDirectory()) {
        filePath = join(filePath, 'index.html');
      }
      sendFile(response, filePath);
    })
    .catch(() => sendFile(response, join(DIST, 'index.html'), 200));
});

server.listen(PORT, HOST, () => {
  if (!existsSync(join(DIST, 'index.html'))) {
    console.error('[serve] dist/index.html 不存在，请先运行 npm run build');
    process.exit(1);
  }
  console.log(`[serve] 拉伸试验预览台构建产物托管于 http://${HOST}:${PORT}/`);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => server.close(() => process.exit(0)));
}
