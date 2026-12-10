import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { readFile, readdir, stat, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, join, normalize, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(fileURLToPath(new URL('.', import.meta.url)), '..', 'dist');
const port = Number(process.env.PORT || 4173);
const host = process.env.HOST || '127.0.0.1';
const failures = new Map();
const baseline = new Map();

const mime = {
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
  '.avif': 'image/avif',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.map': 'application/json; charset=utf-8',
};

async function readMaterialFile(id) {
  if (!/^[a-z0-9-]+$/i.test(id)) return null;
  const path = join(root, 'data', 'materials', `${id}.json`);
  try {
    return { path, bytes: await readFile(path) };
  } catch {
    return null;
  }
}

async function snapshotBaseline() {
  const directory = join(root, 'data', 'materials');
  try {
    const files = await readdir(directory);
    await Promise.all(
      files
        .filter((file) => file.endsWith('.json'))
        .map(async (file) => {
          baseline.set(file, await readFile(join(directory, file)));
        }),
    );
  } catch {
    // The control endpoints are optional; serving still works without a build.
  }
}

function applyFailure(pathname) {
  for (const [prefix, value] of failures) {
    if (!pathname.startsWith(prefix)) continue;
    if (value.times > 0) value.times -= 1;
    if (value.times === 0) failures.delete(prefix);
    return value.status;
  }
  return null;
}

async function readBody(request) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  if (chunks.length === 0) return '';
  return Buffer.concat(chunks).toString('utf8');
}

function send(res, status, body, headers = {}) {
  const bytes = Buffer.isBuffer(body) ? body : Buffer.from(body);
  res.writeHead(status, {
    'Content-Length': bytes.byteLength,
    'X-Content-Type-Options': 'nosniff',
    ...headers,
  });
  res.end(bytes);
}

function sendJson(res, status, payload, headers = {}) {
  send(res, status, JSON.stringify(payload), {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
    ...headers,
  });
}

async function serveFile(request, response, pathname, options = {}) {
  let path = normalize(join(root, decodeURIComponent(pathname)));
  if (path !== root && !path.startsWith(`${root}${sep}`)) {
    send(response, 403, 'Forbidden');
    return;
  }
  let info;
  try {
    info = await stat(path);
    if (info.isDirectory()) {
      path = join(path, 'index.html');
      info = await stat(path);
    }
  } catch {
    if (extname(pathname)) {
      send(response, 404, 'Not Found');
    } else {
      await serveFile(request, response, '/index.html');
    }
    return;
  }

  const bytes = await readFile(path);
  const etag = `"${createHash('sha1').update(bytes).digest('base64url').slice(0, 20)}"`;
  if (request.headers['if-none-match'] === etag) {
    response.writeHead(304, { ETag: etag });
    response.end();
    return;
  }

  const headers = {
    ETag: etag,
    'Content-Type': mime[extname(path).toLowerCase()] || 'application/octet-stream',
    ...options.headers,
  };
  if (headers['Cache-Control'] === undefined) {
    headers['Cache-Control'] = pathname.startsWith('/assets/') || pathname.startsWith('/images/')
      ? 'public, max-age=31536000, immutable'
      : 'no-cache';
  }

  if (request.method === 'HEAD') {
    response.writeHead(200, { ...headers, 'Content-Length': bytes.byteLength });
    response.end();
    return;
  }

  response.writeHead(200, { ...headers, 'Content-Length': bytes.byteLength });
  if (options.stream) {
    createReadStream(path).pipe(response);
  } else {
    response.end(bytes);
  }
}

async function handleControl(request, response, url) {
  if (request.method === 'PUT' && url.pathname.startsWith('/__control/materials/')) {
    const id = url.pathname.split('/').at(-1)?.replace(/\.json$/i, '') ?? '';
    if (!/^[a-z0-9-]+$/i.test(id)) {
      sendJson(response, 400, { error: 'invalid material id' });
      return true;
    }
    const body = await readBody(request);
    let detail;
    try {
      detail = JSON.parse(body);
    } catch {
      sendJson(response, 400, { error: 'invalid json' });
      return true;
    }
    if (!detail || detail.id !== id) {
      sendJson(response, 400, { error: 'body id must match route id' });
      return true;
    }
    const target = join(root, 'data', 'materials', `${id}.json`);
    await writeFile(target, `${JSON.stringify(detail, null, 2)}\n`, 'utf8');
    const bytes = await readFile(target);
    sendJson(response, 200, {
      ok: true,
      id,
      revision: createHash('sha1').update(bytes).digest('hex').slice(0, 16),
    });
    return true;
  }

  if (request.method === 'POST' && url.pathname === '/__control/failure') {
    const body = JSON.parse((await readBody(request)) || '{}');
    if (typeof body.path !== 'string') {
      sendJson(response, 400, { error: 'path is required' });
      return true;
    }
    const times = Number(body.times ?? 3);
    failures.set(body.path, {
      status: Number(body.status ?? 503),
      times: Number.isFinite(times) ? times : 3,
    });
    sendJson(response, 200, { ok: true, failures: [...failures.keys()] });
    return true;
  }

  if (request.method === 'DELETE' && url.pathname === '/__control/failure') {
    failures.clear();
    sendJson(response, 200, { ok: true });
    return true;
  }

  if (request.method === 'POST' && url.pathname === '/__control/reset') {
    failures.clear();
    await Promise.all(
      [...baseline].map(([file, bytes]) => writeFile(join(root, 'data', 'materials', file), bytes)),
    );
    sendJson(response, 200, { ok: true, restored: baseline.size });
    return true;
  }

  return false;
}

const server = createServer(async (request, response) => {
  const url = new URL(request.url || '/', `http://${request.headers.host || `${host}:${port}`}`);
  const pathname = url.pathname;

  try {
    if (pathname.startsWith('/__control/')) {
      if (await handleControl(request, response, url)) return;
      sendJson(response, 404, { error: 'unknown control endpoint' });
      return;
    }

    const failureStatus = applyFailure(pathname);
    if (failureStatus !== null) {
      send(response, failureStatus, JSON.stringify({ error: 'temporary failure' }), {
        'Content-Type': 'application/json; charset=utf-8',
        'Cache-Control': 'no-store',
      });
      return;
    }

    if (pathname === '/data/version.json') {
      const directory = join(root, 'data', 'materials');
      const files = await readdir(directory);
      const materials = {};
      await Promise.all(
        files
          .filter((file) => file.endsWith('.json'))
          .map(async (file) => {
            const bytes = await readFile(join(directory, file));
            materials[file.replace(/\.json$/, '')] = createHash('sha1').update(bytes).digest('hex').slice(0, 16);
          }),
      );
      sendJson(response, 200, { generatedAt: new Date().toISOString(), materials });
      return;
    }

    if (pathname.startsWith('/data/revisions/') && pathname.endsWith('.json')) {
      const id = pathname.slice('/data/revisions/'.length, -'.json'.length);
      const material = await readMaterialFile(id);
      if (!material) {
        sendJson(response, 404, { error: 'material not found' });
        return;
      }
      const revision = createHash('sha1').update(material.bytes).digest('hex').slice(0, 16);
      sendJson(
        response,
        200,
        { id, revision },
        {
          ETag: `"rev-${revision}"`,
          'X-Data-Revision': revision,
        },
      );
      return;
    }

    if (pathname.startsWith('/data/materials/') && pathname.endsWith('.json')) {
      const id = pathname.slice('/data/materials/'.length, -'.json'.length);
      const material = await readMaterialFile(id);
      if (!material) {
        send(response, 404, JSON.stringify({ error: 'material not found' }), {
          'Content-Type': 'application/json; charset=utf-8',
          'Cache-Control': 'no-store',
        });
        return;
      }
      const revision = createHash('sha1').update(material.bytes).digest('hex').slice(0, 16);
      const etag = `"data-${revision}"`;
      if (request.headers['if-none-match'] === etag) {
        response.writeHead(304, {
          ETag: etag,
          'X-Data-Revision': revision,
          'Cache-Control': 'no-cache, must-revalidate',
        });
        response.end();
        return;
      }
      const info = await stat(material.path);
      response.writeHead(200, {
        'Content-Type': 'application/json; charset=utf-8',
        'Content-Length': material.bytes.byteLength,
        'Cache-Control': 'no-cache, must-revalidate',
        ETag: etag,
        'Last-Modified': info.mtime.toUTCString(),
        'X-Data-Revision': revision,
      });
      if (request.method === 'HEAD') response.end();
      else response.end(material.bytes);
      return;
    }

    await serveFile(request, response, pathname === '/' ? '/index.html' : pathname);
  } catch (error) {
    send(response, 500, JSON.stringify({ error: error instanceof Error ? error.message : 'server error' }), {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
    });
  }
});

await snapshotBaseline();
server.listen(port, host, () => {
  console.log(`GSB static server: http://${host}:${port}`);
  console.log(`Serving: ${root}`);
});
