import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { extname, join, normalize, resolve, sep } from 'node:path';
import { adjudicateBatch, adjudicateSheetText } from './adjudicate.js';
import { compareWithReference } from './compare.js';
import { loadBatch, loadReference, projectRoot } from './io.js';

const CONTENT_TYPES: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.svg': 'image/svg+xml; charset=utf-8',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
};

function sendJson(response: ServerResponse, status: number, payload: unknown): void {
  const body = JSON.stringify(payload);
  response.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
  response.end(body);
}

function readBody(request: IncomingMessage, limitBytes = 32 * 1024 * 1024): Promise<string> {
  return new Promise((resolveBody, rejectBody) => {
    const chunks: Buffer[] = [];
    let size = 0;
    request.on('data', (chunk: Buffer) => {
      size += chunk.length;
      if (size > limitBytes) {
        rejectBody(new Error('请求体过大'));
        request.destroy();
        return;
      }
      chunks.push(chunk);
    });
    request.on('end', () => resolveBody(Buffer.concat(chunks).toString('utf8')));
    request.on('error', rejectBody);
  });
}

async function handleApi(request: IncomingMessage, response: ServerResponse, pathname: string): Promise<boolean> {
  if (pathname === '/api/health' && request.method === 'GET') {
    sendJson(response, 200, { ok: true, service: 'map-label-style-adjudicator', time: new Date().toISOString() });
    return true;
  }
  if (pathname === '/api/manifest' && request.method === 'GET') {
    const manifestPath = resolve(projectRoot(), 'corpus/manifest.json');
    if (!existsSync(manifestPath)) {
      sendJson(response, 404, { error: 'corpus manifest 不存在，请先运行 npm run generate' });
      return true;
    }
    sendJson(response, 200, JSON.parse(readFileSync(manifestPath, 'utf8')));
    return true;
  }
  if (pathname === '/api/adjudicate' && request.method === 'POST') {
    try {
      const rawBody = await readBody(request);
      const body = rawBody ? (JSON.parse(rawBody) as { batch?: string; css?: string }) : {};
      if (typeof body.css === 'string' && body.css.length > 0) {
        const result = adjudicateSheetText(body.css, {
          batchId: 'API-PASTED-BATCH',
          sheetId: 'API-PASTED-SHEET',
          version: 'local-paste',
          title: '制图员粘贴的声明文本批次',
          sourceSha256: createHash('sha256').update(body.css, 'utf8').digest('hex'),
        });
        sendJson(response, 200, { result, comparison: null });
        return true;
      }
      const name = body.batch ?? 'base';
      const batch = loadBatch(name);
      let comparison = null;
      try {
        const reference = loadReference(name);
        const coveredIds = new Set(reference.records.map((record) => record.id));
        const result = adjudicateBatch(batch, coveredIds);
        comparison = compareWithReference(result, reference);
        sendJson(response, 200, { result, comparison });
      } catch {
        const result = adjudicateBatch(batch);
        sendJson(response, 200, { result, comparison: null });
      }
      return true;
    } catch (error) {
      sendJson(response, 400, { error: error instanceof Error ? error.message : String(error) });
      return true;
    }
  }
  return false;
}

function safeResolve(baseDir: string, urlPath: string): string | null {
  const decoded = decodeURIComponent(urlPath.split('?')[0] ?? '/');
  const relative = normalize(decoded).replace(/^([/\\])+/, '');
  const target = resolve(baseDir, relative);
  const baseWithSep = baseDir.endsWith(sep) ? baseDir : baseDir + sep;
  if (target !== baseDir && !target.startsWith(baseWithSep)) return null;
  return target;
}

export function createWorkbenchServer(root: string = projectRoot()): Server {
  const webDir = resolve(root, 'web');
  const corpusDir = resolve(root, 'corpus');
  const artifactsDir = resolve(root, 'artifacts');

  return createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://127.0.0.1');
    const pathname = url.pathname;

    void handleApi(request, response, pathname).then((handled) => {
      if (handled) return;

      let baseDir = webDir;
      let urlPath = pathname;
      if (pathname.startsWith('/corpus/')) {
        baseDir = corpusDir;
        urlPath = pathname.slice('/corpus'.length);
      } else if (pathname.startsWith('/artifacts/')) {
        baseDir = artifactsDir;
        urlPath = pathname.slice('/artifacts'.length);
      } else if (pathname === '/' || pathname === '/index.html') {
        urlPath = '/index.html';
      }

      const filePath = safeResolve(baseDir, urlPath);
      if (!filePath || !existsSync(filePath) || !statSync(filePath).isFile()) {
        response.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        response.end('404 Not Found');
        return;
      }
      const contentType = CONTENT_TYPES[extname(filePath).toLowerCase()] ?? 'application/octet-stream';
      response.writeHead(200, {
        'Content-Type': contentType,
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
      });
      response.end(readFileSync(filePath));
    }).catch((error) => {
      sendJson(response, 500, { error: error instanceof Error ? error.message : String(error) });
    });
  });
}

export function startWorkbenchServer(port = 4231, host = '127.0.0.1'): Promise<Server> {
  return new Promise((resolveServer, rejectServer) => {
    const server = createWorkbenchServer();
    server.once('error', rejectServer);
    server.listen(port, host, () => resolveServer(server));
  });
}

export { join };
