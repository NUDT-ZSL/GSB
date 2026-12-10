import { createServer } from "node:http";
import { createReadStream, existsSync, readFileSync, statSync } from "node:fs";
import { extname, join, normalize, resolve, sep } from "node:path";
import { brotliCompressSync, constants as zlibConstants, gzipSync } from "node:zlib";

const ROOT = resolve(process.cwd());
const PORT = Number(process.env.PORT || process.argv[2] || 4173);
const HOST = process.env.HOST || "127.0.0.1";

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml; charset=utf-8",
  ".woff2": "font/woff2",
  ".png": "image/png",
  ".webp": "image/webp",
  ".ico": "image/x-icon",
  ".txt": "text/plain; charset=utf-8",
  ".md": "text/markdown; charset=utf-8"
};

const COMPRESSIBLE = new Set([".html", ".js", ".mjs", ".css", ".json", ".svg", ".txt", ".md"]);
const compressionCache = new Map();

function compressedBody(file, stat, encoding) {
  const key = `${file}:${stat.mtimeMs}:${encoding}`;
  const cached = compressionCache.get(key);
  if (cached) return cached;
  const body = readFileCompressed(file, encoding);
  if (compressionCache.size > 60) compressionCache.clear();
  compressionCache.set(key, body);
  return body;
}

function readFileCompressed(file, encoding) {
  const input = readFileSync(file);
  return encoding === "br" ? brotliCompressSync(input, {
    params: {
      [zlibConstants.BROTLI_PARAM_QUALITY]: 5,
      [zlibConstants.BROTLI_PARAM_SIZE_HINT]: input.length
    }
  }) : gzipSync(input, { level: 6 });
}

function safeFilePath(urlPath) {
  let pathname;
  try {
    pathname = decodeURIComponent(new URL(urlPath, "http://local").pathname);
  } catch {
    return null;
  }
  if (pathname === "/") pathname = "/index.html";
  const relative = normalize(pathname.replace(/^\/+/, ""));
  const file = resolve(join(ROOT, relative));
  if (file !== ROOT && !file.startsWith(ROOT + sep)) return null;
  return file;
}

const server = createServer((req, res) => {
  if (req.method !== "GET" && req.method !== "HEAD") {
    res.writeHead(405, { Allow: "GET, HEAD" });
    res.end("Method Not Allowed");
    return;
  }

  if (req.url === "/health") {
    res.writeHead(200, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
    res.end(JSON.stringify({ ok: true, root: ROOT }));
    return;
  }

  const file = safeFilePath(req.url || "/");
  if (!file || !existsSync(file) || !statSync(file).isFile()) {
    res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" });
    res.end("Not Found");
    return;
  }

  const stat = statSync(file);
  const ext = extname(file).toLowerCase();
  const headers = {
    "Content-Type": MIME[ext] || "application/octet-stream",
    "Cache-Control": ext === ".html" ? "no-cache" : "public, max-age=300, must-revalidate",
    "X-Content-Type-Options": "nosniff",
    "Access-Control-Allow-Origin": "*"
  };

  const accepts = req.headers["accept-encoding"] || "";
  const canCompress = COMPRESSIBLE.has(ext) && stat.size > 512;
  let body = null;
  if (canCompress && /\bbr\b/.test(accepts)) {
    body = compressedBody(file, stat, "br");
    headers["Content-Encoding"] = "br";
  } else if (canCompress && /\bgzip\b/.test(accepts)) {
    body = compressedBody(file, stat, "gzip");
    headers["Content-Encoding"] = "gzip";
  }

  headers["Content-Length"] = body ? body.length : stat.size;
  headers["Vary"] = "Accept-Encoding";

  res.writeHead(200, headers);
  if (req.method === "HEAD") {
    res.end();
    return;
  }
  if (body) {
    res.end(body);
  } else {
    createReadStream(file).pipe(res);
  }
});

server.listen(PORT, HOST, () => {
  console.log(`断面读图工作台已启动: http://${HOST}:${PORT}/`);
});
