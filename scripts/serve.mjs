import http from "node:http";
import { createReadStream, statSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import { extname, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { dirname } from "node:path";
import zlib from "node:zlib";

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".txt": "text/plain; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".webp": "image/webp",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
  ".ttf": "font/ttf",
  ".ico": "image/x-icon",
  ".map": "application/json; charset=utf-8",
};

const COMPRESSIBLE = new Set([".html", ".js", ".mjs", ".css", ".json", ".txt", ".svg", ".map"]);

export function startStaticServer(root, options = {}) {
  const rootAbs = resolve(root);
  const port = options.port ?? 0;
  const host = options.host ?? "127.0.0.1";
  const onRequest = options.onRequest ?? null;

  const server = http.createServer(async (req, res) => {
    const started = process.hrtime.bigint();
    const sendLog = (status, bytes) => {
      if (!onRequest) return;
      onRequest({
        ts: new Date().toISOString(),
        method: req.method,
        url: req.url,
        status,
        bytes,
        durationMs: Number(process.hrtime.bigint() - started) / 1e6,
      });
    };

    try {
      const url = new URL(req.url ?? "/", `http://${host}`);
      let pathname = decodeURIComponent(url.pathname);
      if (pathname === "/") pathname = "/index.html";
      const filePath = normalize(join(rootAbs, pathname));
      if (!filePath.startsWith(`${rootAbs}/`) && filePath !== rootAbs) {
        res.writeHead(403, { "Content-Type": "text/plain; charset=utf-8" });
        res.end("403 Forbidden");
        sendLog(403, 0);
        return;
      }
      if (!existsSync(filePath) || statSync(filePath).isDirectory()) {
        if (!extname(pathname)) {
          const indexPath = join(rootAbs, "index.html");
          if (existsSync(indexPath)) {
            await serveFile(indexPath, req, res, "text/html; charset=utf-8", true, sendLog);
            return;
          }
        }
        res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
        res.end("404 Not Found");
        sendLog(404, 0);
        return;
      }
      const ext = extname(filePath).toLowerCase();
      const type = MIME[ext] ?? "application/octet-stream";
      await serveFile(filePath, req, res, type, COMPRESSIBLE.has(ext), sendLog);
    } catch (error) {
      res.writeHead(500, { "Content-Type": "text/plain; charset=utf-8" });
      res.end(`500 ${error?.message ?? error}`);
      sendLog(500, 0);
    }
  });

  return new Promise((resolveServer, reject) => {
    server.once("error", reject);
    server.listen(port, host, () => {
      const address = server.address();
      const actualPort = typeof address === "object" && address ? address.port : port;
      resolveServer({
        server,
        rootAbs,
        host,
        port: actualPort,
        url: `http://${host}:${actualPort}`,
        close: () => new Promise((closeResolve) => server.close(() => closeResolve())),
      });
    });
  });
}

async function serveFile(filePath, req, res, contentType, compressible, sendLog) {
  const acceptEncoding = req.headers["accept-encoding"] ?? "";
  const useGzip = compressible && acceptEncoding.includes("gzip");
  if (useGzip) {
    const raw = await readFile(filePath);
    const body = zlib.gzipSync(raw, { level: 6 });
    res.writeHead(200, {
      "Content-Type": contentType,
      "Content-Length": body.length,
      "Content-Encoding": "gzip",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
      "X-Served-Build": "gsb-braille-proofing-current",
    });
    if (req.method !== "HEAD") res.end(body);
    else res.end();
    sendLog(200, body.length);
    return;
  }
  const stat = statSync(filePath);
  res.writeHead(200, {
    "Content-Type": contentType,
    "Content-Length": stat.size,
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Served-Build": "gsb-braille-proofing-current",
  });
  if (req.method === "HEAD") {
    res.end();
    sendLog(200, stat.size);
    return;
  }
  createReadStream(filePath).pipe(res);
  res.on("finish", () => sendLog(200, stat.size));
}

const invokedPath = process.argv[1] ? resolve(process.argv[1]) : "";
if (invokedPath === fileURLToPath(import.meta.url)) {
  const root = process.argv[2] ?? "dist";
  const port = Number(process.argv[3] ?? 8131);
  const here = dirname(fileURLToPath(import.meta.url));
  const rootAbs = resolve(here, "..", root);
  startStaticServer(rootAbs, {
    port,
    onRequest: (log) => console.log(`${log.status} ${log.method} ${log.url} ${log.bytes}B`),
  }).then((info) => {
    console.log(`[serve] ${info.rootAbs} -> ${info.url}`);
  });
}
