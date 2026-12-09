import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { existsSync, statSync } from 'node:fs';
import { join, normalize, resolve, extname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..');
const rootArg = process.argv[2] ?? 'dist';
const portArg = Number(process.argv[3] ?? process.env.PORT ?? 8137);
const SERVE_ROOT = resolve(ROOT, rootArg);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.jsonl': 'application/x-jsonlines; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
};

function safePath(urlPath) {
  const decoded = decodeURIComponent(urlPath.split('?')[0]);
  const normalized = normalize(decoded).replace(/^(\.\.[/\\])+/, '');
  return resolve(SERVE_ROOT, normalized.replace(/^[/\\]+/, ''));
}

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url ?? '/', 'http://127.0.0.1');
    let filePath = safePath(url.pathname);
    if (!filePath.startsWith(SERVE_ROOT)) {
      res.writeHead(403); res.end('forbidden'); return;
    }
    if (!existsSync(filePath) || statSync(filePath).isDirectory()) {
      const indexFallback = join(filePath, 'index.html');
      if (existsSync(indexFallback)) filePath = indexFallback;
      else if (url.pathname === '/' || url.pathname === '') filePath = join(SERVE_ROOT, 'web', 'index.html');
      else { res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' }); res.end('not found'); return; }
    }
    const ext = extname(filePath).toLowerCase();
    const data = await readFile(filePath);
    res.writeHead(200, {
      'content-type': MIME[ext] ?? 'application/octet-stream',
      'cache-control': 'no-store',
    });
    res.end(data);
  } catch (error) {
    res.writeHead(500, { 'content-type': 'text/plain; charset=utf-8' });
    res.end(String(error));
  }
});

server.listen(portArg, '127.0.0.1', () => {
  const address = server.address();
  const port = typeof address === 'object' && address ? address.port : portArg;
  console.log(`SERVE_READY http://127.0.0.1:${port}/web/index.html root=${SERVE_ROOT}`);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => server.close(() => process.exit(0)));
}
