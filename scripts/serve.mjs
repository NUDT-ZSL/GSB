import { createReadStream } from "node:fs";
import { stat } from "node:fs/promises";
import { createServer } from "node:http";
import path from "node:path";
import { brotliCompressSync, constants as zlibConstants, gzipSync } from "node:zlib";

const root = path.resolve(process.argv[2] ?? "dist");
const port = Number(process.argv[3] ?? process.env.PORT ?? 8080);
const host = process.env.HOST ?? "127.0.0.1";

const MIME = new Map([
  [".html", "text/html; charset=utf-8"],
  [".js", "text/javascript; charset=utf-8"],
  [".css", "text/css; charset=utf-8"],
  [".json", "application/json; charset=utf-8"],
  [".svg", "image/svg+xml; charset=utf-8"],
  [".png", "image/png"],
  [".webp", "image/webp"],
  [".avif", "image/avif"],
  [".woff2", "font/woff2"],
  [".txt", "text/plain; charset=utf-8"]
]);

function cacheControl(urlPath) {
  if (urlPath.includes("/assets/")) return "public, max-age=31536000, immutable";
  if (urlPath.includes("/data/") && !urlPath.endsWith("/index.json")) {
    return "public, max-age=31536000, immutable";
  }
  return "no-cache";
}

function safePath(urlPath) {
  let decoded;
  try {
    decoded = decodeURIComponent(urlPath.split("?")[0] ?? "/");
  } catch {
    return null;
  }
  if (decoded === "/") decoded = "/index.html";
  if (decoded.endsWith("/")) decoded += "index.html";
  const resolved = path.resolve(root, `.${decoded}`);
  return resolved === root || resolved.startsWith(`${root}${path.sep}`) ? resolved : null;
}

function compress(body, encoding) {
  if (encoding.includes("br")) {
    return {
      body: brotliCompressSync(body, {
        params: { [zlibConstants.BROTLI_PARAM_QUALITY]: 5 }
      }),
      encoding: "br"
    };
  }
  if (encoding.includes("gzip")) {
    return { body: gzipSync(body, { level: 8 }), encoding: "gzip" };
  }
  return { body, encoding: null };
}

const server = createServer(async (request, response) => {
  const started = Date.now();
  const requestUrl = request.url ?? "/";
  const filePath = safePath(requestUrl);
  if (!filePath) {
    response.writeHead(400, { "Content-Type": "text/plain; charset=utf-8" });
    response.end("Bad request");
    return;
  }

  let info;
  try {
    info = await stat(filePath);
  } catch {
    response.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
    response.end("Not found");
    return;
  }
  if (!info.isFile()) {
    response.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
    response.end("Not found");
    return;
  }

  const extension = path.extname(filePath).toLowerCase();
  const contentType = MIME.get(extension) ?? "application/octet-stream";
  const compressible = /^(text\/|application\/(json|javascript)|image\/svg)/.test(contentType);
  const headers = {
    "Content-Type": contentType,
    "Cache-Control": cacheControl(requestUrl),
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin"
  };

  if (request.method === "HEAD") {
    response.writeHead(200, { ...headers, "Content-Length": info.size });
    response.end();
    return;
  }

  if (compressible && info.size < 4 * 1024 * 1024) {
    const { readFile } = await import("node:fs/promises");
    const raw = await readFile(filePath);
    const selected = compress(raw, request.headers["accept-encoding"] ?? "");
    if (selected.encoding) {
      response.writeHead(200, {
        ...headers,
        "Content-Encoding": selected.encoding,
        "Content-Length": selected.body.byteLength,
        Vary: "Accept-Encoding"
      });
      response.end(request.method === "HEAD" ? undefined : selected.body);
      console.log(`${request.method} ${requestUrl} 200 ${selected.body.byteLength}B ${Date.now() - started}ms`);
      return;
    }
  }

  response.writeHead(200, { ...headers, "Content-Length": info.size });
  createReadStream(filePath).pipe(response);
  console.log(`${request.method} ${requestUrl} 200 ${info.size}B ${Date.now() - started}ms`);
});

server.listen(port, host, () => {
  console.log(`Static exhibit host: http://${host}:${port}/ (root: ${root})`);
});
