import { createServer } from 'node:http';
import { createReadStream, existsSync, statSync } from 'node:fs';
import { extname, join, normalize, resolve } from 'node:path';
import { mkdirSync, appendFileSync } from 'node:fs';

const root = resolve(process.argv[2] || 'dist');
const port = Number(process.env.PORT || 4173);
const logFile = process.env.REQUEST_LOG || join(root, '.request-log.ndjson');
mkdirSync(root, { recursive: true });

const mime = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
};

const server = createServer((req, res) => {
  const url = new URL(req.url, `http://${req.headers.host}`);
  let pathname = decodeURIComponent(url.pathname);
  if (pathname.endsWith('/')) pathname += 'index.html';
  const filePath = normalize(join(root, pathname));
  const safe = filePath.startsWith(root);
  const entry = {
    at: new Date().toISOString(),
    method: req.method,
    path: url.pathname,
    host: req.headers.host,
    referer: req.headers.referer || null,
    remote: req.socket.remoteAddress,
  };
  appendFileSync(logFile, `${JSON.stringify(entry)}\n`);

  if (!safe || !existsSync(filePath) || !statSync(filePath).isFile()) {
    res.statusCode = 404;
    res.end('not found');
    return;
  }
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Content-Type', mime[extname(filePath)] || 'application/octet-stream');
  createReadStream(filePath).pipe(res);
});

server.listen(port, '127.0.0.1', () => {
  console.log(JSON.stringify({ ready: true, root, port, logFile }));
});
