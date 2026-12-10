import { createServer } from 'node:http';
import { createReadStream, existsSync, readFileSync, statSync } from 'node:fs';
import { join, normalize, resolve, extname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

const scriptRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');

function parseArgs(argv) {
  const args = { host: '127.0.0.1', port: Number(process.env.PORT ?? 43127), root: 'dist' };
  for (const argument of argv.slice(2)) {
    if (argument.startsWith('--port=')) args.port = Number(argument.slice(7));
    else if (argument.startsWith('--host=')) args.host = argument.slice(7);
    else if (argument.startsWith('--root=')) args.root = argument.slice(7);
  }
  if (!Number.isFinite(args.port) || args.port === 0) args.port = args.port || 43127;
  return args;
}

const args = parseArgs(process.argv);
const root = resolve(scriptRoot, args.root);

let contentSecurityPolicy = [
  "default-src 'none'",
  "script-src 'self'",
  "style-src 'self'",
  "img-src 'self' data:",
  "font-src 'self'",
  "connect-src 'self'",
  "base-uri 'none'",
  "form-action 'none'",
  "object-src 'none'",
  "frame-ancestors 'none'",
].join('; ');
try {
  const cspDocument = JSON.parse(readFileSync(join(root, 'csp.json'), 'utf8'));
  if (typeof cspDocument.csp === 'string' && cspDocument.csp.length > 0) {
    contentSecurityPolicy = cspDocument.csp;
  }
} catch {
  // The default strict CSP remains available for non-converged builds.
}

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
  ['.webp', 'image/webp'],
  ['.ico', 'image/x-icon'],
  ['.woff2', 'font/woff2'],
  ['.txt', 'text/plain; charset=utf-8'],
]);

function safePath(pathname) {
  const decoded = decodeURIComponent(pathname.split('?')[0]);
  const normalized = normalize(decoded).replace(/^(\.\.[/\\])+/, '');
  const absolute = resolve(root, `.${normalized.startsWith('/') ? normalized : `/${normalized}`}`);
  if (absolute !== root && !absolute.startsWith(root + '/')) return null;
  return absolute;
}

const server = createServer((request, response) => {
  const url = new URL(request.url ?? '/', `http://${args.host}:${args.port}`);
  if (url.pathname === '/__health') {
    response.writeHead(200, { 'content-type': 'application/json; charset=utf-8' });
    response.end(JSON.stringify({ ok: true, port: args.port, root }));
    return;
  }

  const requested = safePath(url.pathname);
  let filePath = requested;
  if (!filePath || !existsSync(filePath) || !statSync(filePath).isFile()) {
    filePath = join(root, 'index.html');
  }
  if (!existsSync(filePath)) {
    response.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' });
    response.end('Not found');
    return;
  }

  const extension = extname(filePath).toLowerCase();
  const isHashedAsset = url.pathname.startsWith('/assets/');
  const headers = {
    'content-type': MIME.get(extension) ?? 'application/octet-stream',
    'x-content-type-options': 'nosniff',
    'referrer-policy': 'no-referrer',
    'permissions-policy': 'camera=(), microphone=(), geolocation=(), interest-cohort=()',
    'content-security-policy': contentSecurityPolicy,
    'cache-control': isHashedAsset ? 'public, max-age=31536000, immutable' : 'no-cache',
  };
  response.writeHead(200, headers);
  createReadStream(filePath).on('error', () => {
    if (!response.headersSent) response.writeHead(500);
    response.end();
  }).pipe(response);
});

server.listen(args.port, args.host, () => {
  console.log(`READY http://${args.host}:${args.port} root=${root}`);
});

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => server.close(() => process.exit(0)));
}
