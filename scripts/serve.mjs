import { createServer } from 'node:http';
import { readFile, stat, appendFile } from 'node:fs/promises';
import { existsSync, mkdirSync } from 'node:fs';
import { dirname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PORT = Number(process.env.PORT || 43210);
const HOST = process.env.HOST || '127.0.0.1';
const DIST_DIR = join(ROOT, 'dist');
const PUBLIC_DIR = join(ROOT, 'public');
const WEB_ROOT = existsSync(join(DIST_DIR, 'index.html')) ? DIST_DIR : PUBLIC_DIR;
const CANARY_LOG = join(ROOT, 'artifacts', 'canary-hits.jsonl');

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
  '.map': 'application/json; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
};

const SECURITY_HEADERS = {
  'Content-Security-Policy': [
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data:",
    "font-src 'self'",
    "connect-src 'self'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
    "object-src 'none'",
  ].join('; '),
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), browsing-topics=()',
  'Cross-Origin-Opener-Policy': 'same-origin',
};

function safeResolve(urlPath) {
  const decoded = decodeURIComponent(urlPath.split('?')[0].split('#')[0]);
  const normalized = normalize(decoded).replace(/^(\.\.[/\\])+/, '');
  const target = resolve(WEB_ROOT, normalized.replace(/^[/\\]+/, ''));
  if (target !== WEB_ROOT && !target.startsWith(WEB_ROOT + '/') && !target.startsWith(WEB_ROOT + '\\')) {
    return null;
  }
  return target;
}

async function logCanary(req) {
  try {
    mkdirSync(dirname(CANARY_LOG), { recursive: true });
    const entry = {
      at: new Date().toISOString(),
      method: req.method,
      path: '/__canary/smoke',
      query: req.url.includes('?') ? req.url.slice(req.url.indexOf('?') + 1) : '',
      userAgent: req.headers['user-agent'] || '',
    };
    await appendFile(CANARY_LOG, `${JSON.stringify(entry)}\n`, 'utf8');
  } catch {
    // 金丝雀日志失败不影响静态服务
  }
}

export function createStudioServer() {
  return createServer(async (req, res) => {
    try {
      const url = new URL(req.url || '/', `http://${HOST}:${PORT}`);
      for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
        res.setHeader(name, value);
      }

      if (url.pathname === '/__health') {
        res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
        res.end(JSON.stringify({ ok: true, service: 'comic-merge-adjudication-studio', port: PORT, webRoot: WEB_ROOT }));
        return;
      }

      if (url.pathname === '/__canary/smoke') {
        await logCanary(req);
        res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
        res.end(JSON.stringify({ ok: true, canary: 'smoke', at: new Date().toISOString() }));
        return;
      }

      if (req.method !== 'GET' && req.method !== 'HEAD') {
        res.writeHead(405, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Method Not Allowed');
        return;
      }

      let pathname = url.pathname;
      if (pathname === '/') pathname = '/index.html';
      let target = safeResolve(pathname);
      if (!target) {
        res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Forbidden');
        return;
      }

      let fileStat;
      try {
        fileStat = await stat(target);
      } catch {
        if (pathname.startsWith('/assets/') || pathname.startsWith('/data/') || pathname.startsWith('/ref/')) {
          res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
          res.end('Not Found');
          return;
        }
        target = join(WEB_ROOT, 'index.html');
        fileStat = await stat(target);
      }

      if (fileStat.isDirectory()) target = join(target, 'index.html');
      const ext = target.slice(target.lastIndexOf('.'));
      res.writeHead(200, {
        'Content-Type': MIME[ext] || 'application/octet-stream',
        'Cache-Control': ext === '.html' ? 'no-cache' : 'public, max-age=300',
      });
      const body = await readFile(target);
      res.end(req.method === 'HEAD' ? undefined : body);
    } catch (error) {
      res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(`server error: ${error instanceof Error ? error.message : String(error)}`);
    }
  });
}

const invoked = process.argv[1] ? resolve(process.argv[1]) : '';
if (invoked === fileURLToPath(import.meta.url)) {
  const server = createStudioServer();
  server.listen(PORT, HOST, () => {
    console.log(`[serve] comic merge studio on http://${HOST}:${PORT} (webRoot=${WEB_ROOT})`);
  });
  const shutdown = () => server.close(() => process.exit(0));
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}
