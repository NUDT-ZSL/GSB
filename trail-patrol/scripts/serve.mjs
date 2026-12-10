import { createReadStream, existsSync, readFileSync, statSync } from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { appendFileSync, mkdirSync } from 'node:fs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const EVIDENCE_DIR = process.env.TRAIL_EVIDENCE_DIR || path.resolve(ROOT, '..', 'artifacts', 'trail');
const PORT = Number(process.env.TRAIL_PORT || 43117);
const HOST = process.env.TRAIL_HOST || '127.0.0.1';
mkdirSync(EVIDENCE_DIR, { recursive: true });
const ACCESS_LOG = path.join(EVIDENCE_DIR, 'server-access.jsonl');

const MOUNTS = [
  { prefix: '/lite/', key: 'lite', condition: 'lite', scale: 1, dir: path.join(ROOT, 'dist-lite') },
  { prefix: '/full/', key: 'full', condition: 'full', scale: 1, dir: path.join(ROOT, 'dist-full') },
  { prefix: '/lite-3x/', key: 'lite-3x', condition: 'lite', scale: 3, dir: path.join(ROOT, 'dist-lite-3x') },
  { prefix: '/full-3x/', key: 'full-3x', condition: 'full', scale: 3, dir: path.join(ROOT, 'dist-full-3x') },
];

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
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.map': 'application/json; charset=utf-8',
};

const buildInfoCache = new Map();
function readBuildInfo(mount) {
  if (buildInfoCache.has(mount.key)) return buildInfoCache.get(mount.key);
  const file = path.join(mount.dir, 'build-info.json');
  let info = null;
  if (existsSync(file)) {
    try { info = JSON.parse(readFileSync(file, 'utf8')); } catch { info = null; }
  }
  buildInfoCache.set(mount.key, info);
  return info;
}

function logAccess(entry) {
  try { appendFileSync(ACCESS_LOG, `${JSON.stringify({ at: new Date().toISOString(), ...entry })}\n`); } catch { /* 日志失败不影响托管 */ }
}

function sendText(res, status, body, contentType = 'text/plain; charset=utf-8') {
  res.writeHead(status, { 'Content-Type': contentType, 'Content-Length': Buffer.byteLength(body) });
  res.end(body);
}

const server = http.createServer((req, res) => {
  const started = Date.now();
  const url = new URL(req.url || '/', `http://${HOST}:${PORT}`);
  const pathname = decodeURIComponent(url.pathname);

  if (pathname === '/health') {
    sendText(res, 200, JSON.stringify({ ok: true, port: PORT, mounts: MOUNTS.map(({ prefix, key, condition, scale, dir }) => ({ prefix, key, condition, scale, exists: existsSync(dir) })) }, null, 2), 'application/json; charset=utf-8');
    return;
  }

  if (pathname === '/' || pathname === '/index.html') {
    const links = MOUNTS.map((mount) => `<li><a href="${mount.prefix}">${mount.key}</a> — ${mount.condition} ×${mount.scale}（${mount.dir}）</li>`).join('');
    sendText(res, 200, `<!doctype html><meta charset="utf-8"><title>Trail Patrol Static Host</title><body><h1>步道巡查同源构建托管</h1><ul>${links}</ul></body>`, 'text/html; charset=utf-8');
    return;
  }

  const mount = MOUNTS.find((item) => pathname.startsWith(item.prefix));
  if (!mount) {
    logAccess({ method: req.method, path: pathname, status: 404, mount: null, bytes: 0, durationMs: Date.now() - started });
    sendText(res, 404, 'Not found');
    return;
  }

  if (pathname === mount.prefix.slice(0, -1)) {
    res.writeHead(302, { Location: mount.prefix });
    res.end();
    return;
  }

  let relative = pathname.slice(mount.prefix.length);
  if (!relative || relative.endsWith('/')) relative = `${relative}index.html`;
  const filePath = path.normalize(path.join(mount.dir, relative));
  if (!filePath.startsWith(path.normalize(mount.dir) + path.sep) && filePath !== path.normalize(mount.dir)) {
    logAccess({ method: req.method, path: pathname, mount: mount.key, status: 403, bytes: 0, durationMs: Date.now() - started });
    sendText(res, 403, 'Forbidden');
    return;
  }

  if (!existsSync(filePath) || !statSync(filePath).isFile()) {
    logAccess({ method: req.method, path: pathname, mount: mount.key, status: 404, bytes: 0, durationMs: Date.now() - started });
    sendText(res, 404, 'Not found');
    return;
  }

  const stat = statSync(filePath);
  const ext = path.extname(filePath).toLowerCase();
  const headers = {
    'Content-Type': MIME[ext] || 'application/octet-stream',
    'Content-Length': stat.size,
    'X-Content-Type-Options': 'nosniff',
    'X-Trail-Mount': mount.key,
    'X-Export-Condition': mount.condition,
    'X-Data-Scale': String(mount.scale),
  };
  const buildInfo = readBuildInfo(mount);
  if (buildInfo) {
    headers['X-Build-Id'] = buildInfo.buildId;
    headers['X-Source-Fingerprint'] = buildInfo.sourceFingerprint;
    headers['X-Artifact-Fingerprint'] = buildInfo.artifactFingerprint;
  }
  if (relative === 'sw.js') headers['Service-Worker-Allowed'] = mount.prefix;
  if (relative === 'index.html' || relative === 'sw.js' || relative === 'sw-manifest.json') {
    headers['Cache-Control'] = 'no-cache';
  } else if (pathname.includes('/assets/')) {
    headers['Cache-Control'] = 'public, max-age=31536000, immutable';
  } else {
    headers['Cache-Control'] = 'public, max-age=3600';
  }

  res.writeHead(200, headers);
  const stream = createReadStream(filePath);
  stream.on('error', () => {
    if (!res.headersSent) sendText(res, 500, 'Internal server error');
    else res.destroy();
  });
  res.on('finish', () => {
    logAccess({
      method: req.method,
      path: pathname,
      mount: mount.key,
      status: 200,
      bytes: stat.size,
      contentType: headers['Content-Type'],
      buildId: buildInfo?.buildId ?? null,
      durationMs: Date.now() - started,
    });
  });
  stream.pipe(res);
});

server.listen(PORT, HOST, () => {
  console.log(`[serve] trail builds at http://${HOST}:${PORT}/`);
  for (const mount of MOUNTS) console.log(`[serve] ${mount.prefix} -> ${mount.dir} ${existsSync(mount.dir) ? 'ready' : 'MISSING'}`);
});

function shutdown() {
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 1000).unref();
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
