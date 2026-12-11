import { createServer } from "node:http";
import { existsSync, readFileSync, statSync } from "node:fs";
import { extname, resolve, sep } from "node:path";
import { brotliCompressSync, constants as zlibConstants, gzipSync } from "node:zlib";

const root = resolve(process.env.SERVE_ROOT ?? "dist");
const port = Number(process.argv[2] ?? process.env.PORT ?? 4173);
const host = process.env.HOST ?? "127.0.0.1";
const compressedCache = new Map();

const mimeTypes = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".woff2": "font/woff2",
  ".woff": "font/woff",
  ".ico": "image/x-icon",
  ".txt": "text/plain; charset=utf-8"
};

const textLike = new Set([".html", ".js", ".mjs", ".css", ".json", ".svg", ".txt"]);

function cacheKey(pathname, encoding, mtimeMs) {
  return `${pathname}|${encoding}|${mtimeMs}`;
}

function maybeCompress(buffer, pathname, extension, mtimeMs, acceptEncoding) {
  if (!textLike.has(extension) || buffer.byteLength < 900) return null;
  const encoding = /\bbr\b/.test(acceptEncoding) ? "br" : /\bgzip\b/.test(acceptEncoding) ? "gzip" : "";
  if (!encoding) return null;
  const key = cacheKey(pathname, encoding, mtimeMs);
  const cached = compressedCache.get(key);
  if (cached) return { encoding, buffer: cached };
  const compressed =
    encoding === "br"
      ? brotliCompressSync(buffer, {
          params: {
            [zlibConstants.BROTLI_PARAM_QUALITY]: 7,
            [zlibConstants.BROTLI_PARAM_LGWIN]: 22
          }
        })
      : gzipSync(buffer, { level: 7 });
  compressedCache.set(key, compressed);
  return { encoding, buffer: compressed };
}

const server = createServer((request, response) => {
  const startedAt = performance.now();
  const url = new URL(request.url ?? "/", `http://${request.headers.host ?? `${host}:${port}`}`);
  const pathname = decodeURIComponent(url.pathname);

  if (pathname === "/health" || pathname === "/__health") {
    response.writeHead(200, {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store"
    });
    response.end(JSON.stringify({ ok: true, root, uptime: process.uptime() }));
    return;
  }

  const requested = pathname === "/" ? "index.html" : pathname.replace(/^\/+/, "");
  let filePath = resolve(root, requested);
  if (!filePath.startsWith(`${root}${sep}`) && filePath !== root) {
    response.writeHead(403, { "content-type": "text/plain; charset=utf-8" });
    response.end("forbidden");
    return;
  }
  if (existsSync(filePath) && statSync(filePath).isDirectory()) filePath = resolve(filePath, "index.html");
  if (!existsSync(filePath)) {
    response.writeHead(404, { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" });
    response.end(`not found: ${pathname}`);
    return;
  }

  const stat = statSync(filePath);
  const extension = extname(filePath).toLowerCase();
  const body = readFileSync(filePath);
  const acceptEncoding = String(request.headers["accept-encoding"] ?? "");
  const compressed = maybeCompress(body, pathname, extension, stat.mtimeMs, acceptEncoding);
  const headers = {
    "content-type": mimeTypes[extension] ?? "application/octet-stream",
    "cache-control":
      extension === ".html"
        ? "no-cache"
        : pathname.includes("/assets/") && /\.[a-f0-9]{8,}\./.test(pathname)
          ? "public, max-age=31536000, immutable"
          : extension === ".woff2"
            ? "public, max-age=31536000, immutable"
            : "public, max-age=3600",
    etag: `W/"${stat.size.toString(16)}-${Math.floor(stat.mtimeMs).toString(16)}"`,
    "x-content-type-options": "nosniff",
    vary: "Accept-Encoding"
  };
  if (compressed) {
    headers["content-encoding"] = compressed.encoding;
    headers["content-length"] = String(compressed.buffer.byteLength);
  } else {
    headers["content-length"] = String(body.byteLength);
  }
  if (request.method === "HEAD") {
    response.writeHead(200, headers);
    response.end();
    return;
  }
  if (request.headers["if-none-match"] === headers.etag) {
    response.writeHead(304, headers);
    response.end();
    return;
  }
  response.writeHead(200, headers);
  response.end(compressed?.buffer ?? body);
  if (process.env.SERVE_LOG === "1") {
    console.log(`${request.method} ${pathname} ${response.statusCode} ${(performance.now() - startedAt).toFixed(1)}ms`);
  }
});

server.listen(port, host, () => {
  console.log(`gantry workbench: http://${host}:${port}/ (root ${root})`);
});
