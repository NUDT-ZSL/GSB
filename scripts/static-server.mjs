import { createServer } from 'node:http';
import { createReadStream, existsSync, statSync } from 'node:fs';
import { mkdirSync, appendFileSync } from 'node:fs';
import { dirname, extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const rootDir = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const args = new Map(process.argv.slice(2).reduce((acc, argument, index, array) => {
  if (argument.startsWith('--')) acc.push([argument.slice(2), array[index + 1] && !array[index + 1].startsWith('--') ? array[index + 1] : '']);
  return acc;
}, []));

const standardRoot = resolve(rootDir, args.get('standard') || 'dist-standard');
const scaleRoot = resolve(rootDir, args.get('scale') || 'dist-scale');
const port = Number(args.get('port') || 8157);
const host = args.get('host') || '127.0.0.1';
const requestLog = process.env.GSB_SERVER_REQUEST_LOG || '';
if (requestLog) mkdirSync(dirname(resolve(requestLog)), { recursive: true });

const MIME = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.jpg', 'image/jpeg'],
  ['.jpeg', 'image/jpeg'],
  ['.png', 'image/png'],
  ['.webp', 'image/webp'],
  ['.webm', 'video/webm'],
  ['.ico', 'image/x-icon'],
  ['.ttc', 'font/collection'],
  ['.woff2', 'font/woff2'],
]);

function writeLog(entry) {
  const line = JSON.stringify({ at: new Date().toISOString(), ...entry });
  process.stdout.write(`${line}\n`);
  if (requestLog) {
    try { appendFileSync(requestLog, `${line}\n`); } catch { /* logging must not serve failure */ }
  }
}

function sendFile(response, filePath, statusCode = 200) {
  if (!existsSync(filePath) || !statSync(filePath).isFile()) return false;
  const extension = extname(filePath).toLowerCase();
  response.writeHead(statusCode, {
    'Content-Type': MIME.get(extension) || 'application/octet-stream',
    'Cache-Control': filePath.includes(`${sep}assets${sep}`) || filePath.includes(`${sep}media${sep}`)
      ? 'public, max-age=31536000, immutable'
      : 'no-cache',
    'X-Content-Type-Options': 'nosniff',
  });
  createReadStream(filePath).on('error', () => {
    if (!response.headersSent) response.writeHead(500);
    response.end();
  }).pipe(response);
  return true;
}

const sep = process.platform === 'win32' ? '\\' : '/';

const server = createServer((request, response) => {
  const started = performance.now();
  const url = new URL(request.url || '/', `http://${host}:${port}`);
  const pathname = decodeURIComponent(url.pathname);
  let profile = 'standard';
  let root = standardRoot;
  let relative = pathname;

  if (pathname === '/' || pathname === '') {
    response.writeHead(302, { Location: '/standard/' });
    response.end();
    return;
  }
  if (pathname === '/standard') {
    response.writeHead(302, { Location: '/standard/' });
    response.end();
    return;
  }
  if (pathname.startsWith('/standard/') || pathname === '/standard') {
    profile = 'standard';
    root = standardRoot;
    relative = pathname.slice('/standard'.length) || '/';
  } else if (pathname.startsWith('/scale/') || pathname === '/scale') {
    profile = 'scale';
    root = scaleRoot;
    relative = pathname.slice('/scale'.length) || '/';
  }

  const safeRelative = normalize(relative).replace(/^([/\\])+/, '');
  const filePath = resolve(root, safeRelative);
  if (!filePath.startsWith(root + sep) && filePath !== root) {
    response.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
    response.end('Forbidden');
    writeLog({ event: 'request', profile, method: request.method, path: pathname, status: 403, durationMs: Math.round(performance.now() - started) });
    return;
  }

  let candidate = filePath;
  if ((relative.endsWith('/') || relative === '') && !existsSync(candidate) || statSafeIsDirectory(candidate)) {
    candidate = join(root, 'index.html');
  }
  if (!sendFile(response, candidate)) {
    response.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    response.end('Not found');
    writeLog({ event: 'request', profile, method: request.method, path: pathname, status: 404, durationMs: Math.round(performance.now() - started) });
    return;
  }
  response.on('finish', () => {
    writeLog({
      event: 'request',
      profile,
      method: request.method,
      path: pathname,
      status: response.statusCode,
      bytes: Number(response.getHeader('content-length') || 0),
      durationMs: Math.round(performance.now() - started),
    });
  });
});

function statSafeIsDirectory(filePath) {
  try { return statSync(filePath).isDirectory(); } catch { return false; }
}

server.listen(port, host, () => {
  const address = server.address();
  const actualPort = typeof address === 'object' && address ? address.port : port;
  process.stdout.write(`${JSON.stringify({ event: 'server-listening', host, port: actualPort, standardRoot, scaleRoot })}\n`);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => server.close(() => process.exit(0)));
}
