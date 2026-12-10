// 托管 dist/ 静态产物：所有响应带 X-Build-Id，支持 SPA 回退与 release-manifest。
import { createServer } from 'node:http';
import { readFileSync, existsSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, normalize } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const dist = join(root, 'dist');
const port = Number(process.env.PORT ?? 4321);

const manifest = JSON.parse(readFileSync(join(dist, 'release-manifest.json'), 'utf8'));
const buildId = manifest.buildId;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
};

function resolveFile(urlPath) {
  const clean = decodeURIComponent(urlPath.split('?')[0]);
  const normalized = normalize(clean).replace(/^(\.\.[/\\])+/, '');
  let filePath = join(dist, normalized);
  if (!existsSync(filePath) || statSync(filePath).isDirectory()) {
    filePath = join(dist, 'index.html');
  }
  return filePath;
}

const server = createServer((req, res) => {
  try {
    const filePath = resolveFile(req.url ?? '/');
    const data = readFileSync(filePath);
    const ext = filePath.slice(filePath.lastIndexOf('.'));
    res.writeHead(200, {
      'Content-Type': MIME[ext] ?? 'application/octet-stream',
      'X-Build-Id': buildId,
      'Cache-Control': 'no-store',
    });
    res.end(data);
  } catch (error) {
    res.writeHead(500, { 'X-Build-Id': buildId });
    res.end(String(error));
  }
});

server.listen(port, '127.0.0.1', () => {
  console.log(`serving dist/ on http://127.0.0.1:${port} (build ${buildId})`);
});
