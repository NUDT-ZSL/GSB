import http from 'node:http';
import { createReadStream } from 'node:fs';
import { stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { publishManifest, loadManifestFile } from './publisher.js';
import type { PublishResult, ResourceManifest } from './types.js';

export interface ServerOptions {
  host?: string;
  port?: number;
  releaseRoot: string;
  webRoot: string;
  distRoot?: string;
  manifestDir?: string;
  log?: (message: string) => void;
}

export interface RunningServer {
  server: http.Server;
  host: string;
  port: number;
  url: string;
  close: () => Promise<void>;
}

const CONTENT_TYPES: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.ttf': 'font/ttf',
  '.otf': 'font/otf',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.gfr': 'application/octet-stream',
  '.glyph': 'application/octet-stream',
  '.weight': 'application/octet-stream',
  '.coverage': 'application/octet-stream',
  '.bin': 'application/octet-stream',
  '.map': 'application/json; charset=utf-8',
};

function repositoryRoot(): string {
  const currentFile = fileURLToPath(import.meta.url);
  return path.resolve(path.dirname(currentFile), '..', '..');
}

function sendJson(response: http.ServerResponse, status: number, body: unknown): void {
  const payload = JSON.stringify(body);
  response.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(payload),
    'cache-control': 'no-store',
  });
  response.end(payload);
}

async function readJsonBody(request: http.IncomingMessage, limitBytes = 64 * 1024 * 1024): Promise<unknown> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of request) {
    const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    size += buffer.length;
    if (size > limitBytes) throw new Error('请求体超过 64 MiB 限制');
    chunks.push(buffer);
  }
  if (chunks.length === 0) return {};
  return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}

function safeResolve(root: string, relativePath: string): string | undefined {
  const rootAbsolute = path.resolve(root);
  const target = path.resolve(rootAbsolute, relativePath);
  if (target !== rootAbsolute && !target.startsWith(`${rootAbsolute}${path.sep}`)) return undefined;
  return target;
}

async function serveStaticFile(
  request: http.IncomingMessage,
  response: http.ServerResponse,
  root: string,
  relativePath: string,
  immutable = false,
): Promise<void> {
  const target = safeResolve(root, relativePath);
  if (!target) {
    sendJson(response, 403, { ok: false, error: '路径越界' });
    return;
  }

  let stats: Awaited<ReturnType<typeof stat>>;
  try {
    stats = await stat(target);
  } catch {
    sendJson(response, 404, { ok: false, error: `文件不存在: ${relativePath}` });
    return;
  }

  if (stats.isDirectory()) {
    const index = path.join(target, 'index.html');
    try {
      stats = await stat(index);
    } catch {
      sendJson(response, 404, { ok: false, error: '目录没有 index.html' });
      return;
    }
  }

  const contentType = CONTENT_TYPES[path.extname(target).toLowerCase()] ?? 'application/octet-stream';
  response.writeHead(200, {
    'content-type': contentType,
    'content-length': stats.size,
    'cache-control': immutable ? 'public, max-age=31536000, immutable' : 'no-cache',
  });
  if (request.method === 'HEAD') {
    response.end();
    return;
  }
  const stream = createReadStream(target);
  stream.on('error', () => {
    if (!response.headersSent) sendJson(response, 500, { ok: false, error: '静态文件读取失败' });
    else response.destroy();
  });
  stream.pipe(response);
}

export async function startServer(options: ServerOptions): Promise<RunningServer> {
  const root = repositoryRoot();
  const releaseRoot = path.resolve(options.releaseRoot || path.join(root, 'releases'));
  const webRoot = path.resolve(options.webRoot || path.join(root, 'web'));
  const distRoot = path.resolve(options.distRoot || path.join(root, 'dist'));
  const manifestDir = options.manifestDir ? path.resolve(options.manifestDir) : undefined;
  const host = options.host ?? '127.0.0.1';
  const port = options.port ?? Number(process.env.PORT ?? 4317);

  const server = http.createServer(async (request, response) => {
    try {
      const url = new URL(request.url ?? '/', `http://${host}:${port}`);
      const pathname = decodeURIComponent(url.pathname);

      if (request.method === 'GET' && pathname === '/api/health') {
        sendJson(response, 200, {
          ok: true,
          service: 'font-generation-release-orchestrator',
          time: new Date().toISOString(),
          releaseRoot,
        });
        return;
      }

      if (request.method === 'GET' && pathname === '/api/releases') {
        const entries = await import('node:fs/promises').then((fs) => fs.readdir(releaseRoot, { withFileTypes: true }).catch(() => []));
        const releases = [];
        for (const entry of entries) {
          if (!entry.isDirectory()) continue;
          try {
            const descriptorPath = path.join(releaseRoot, entry.name, 'release.json');
            const descriptor = JSON.parse(await import('node:fs/promises').then((fs) => fs.readFile(descriptorPath, 'utf8')));
            releases.push({
              releaseKey: descriptor.releaseKey,
              manifestId: descriptor.manifestId,
              manifestFingerprint: descriptor.manifestFingerprint,
              targetGeneration: descriptor.targetGeneration,
              generationCount: descriptor.generationCount,
              totalBytes: descriptor.totalBytes,
              checks: descriptor.checks,
              publishedAt: descriptor.publishedAt,
            });
          } catch {
            // Ignore directories that are not release batches.
          }
        }
        sendJson(response, 200, { ok: true, releases });
        return;
      }

      if (request.method === 'POST' && pathname === '/api/publish') {
        const body = (await readJsonBody(request)) as {
          manifestPath?: string;
          manifest?: ResourceManifest;
          releaseRoot?: string;
        };
        const targetReleaseRoot = body.releaseRoot ? path.resolve(body.releaseRoot) : releaseRoot;
        let result: PublishResult;
        if (body.manifest && typeof body.manifest === 'object') {
          result = await publishManifest(body.manifest, { releaseRoot: targetReleaseRoot, baseDir: manifestDir ?? process.cwd() });
        } else if (body.manifestPath) {
          const manifestPath = path.isAbsolute(body.manifestPath)
            ? body.manifestPath
            : path.resolve(manifestDir ?? process.cwd(), body.manifestPath);
          const loaded = await loadManifestFile(manifestPath);
          result = await publishManifest(loaded, { releaseRoot: targetReleaseRoot, manifestPath });
        } else {
          sendJson(response, 400, { ok: false, error: '需要 manifestPath 或 manifest' });
          return;
        }
        sendJson(response, result.ok ? 200 : 422, result);
        return;
      }

      if (pathname.startsWith('/releases/')) {
        await serveStaticFile(request, response, releaseRoot, pathname.slice('/releases/'.length), true);
        return;
      }

      if (pathname.startsWith('/dist/')) {
        await serveStaticFile(request, response, distRoot, pathname.slice('/dist/'.length), false);
        return;
      }

      if (pathname === '/' || pathname === '/index.html') {
        await serveStaticFile(request, response, webRoot, 'index.html', false);
        return;
      }

      if (pathname.startsWith('/web/')) {
        await serveStaticFile(request, response, webRoot, pathname.slice('/web/'.length), false);
        return;
      }

      await serveStaticFile(request, response, webRoot, pathname.replace(/^\/+/, ''), false);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      if (!response.headersSent) sendJson(response, 500, { ok: false, error: message });
      else response.destroy();
    }
  });

  await new Promise<void>((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, host, () => resolve());
  });
  const address = server.address();
  const actualPort = typeof address === 'object' && address ? address.port : port;
  const url = `http://${host}:${actualPort}`;
  options.log?.(`Font release service listening on ${url}`);

  return {
    server,
    host,
    port: actualPort,
    url,
    close: () => new Promise<void>((resolve, reject) => {
      server.close((error) => (error ? reject(error) : resolve()));
    }),
  };
}

export { fileURLToPath };
