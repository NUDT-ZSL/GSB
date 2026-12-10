import { createReadStream } from "node:fs";
import { stat } from "node:fs/promises";
import { createServer } from "node:http";
import { extname, resolve, sep } from "node:path";
import { brotliCompressSync, gzipSync } from "node:zlib";

const rootArg = process.argv.find((arg) => arg.startsWith("--root="));
const root = resolve(rootArg ? rootArg.slice(7) : "dist");
const portArg = process.argv.find((arg) => arg.startsWith("--port="));
const port = Number(portArg ? portArg.slice(7) : process.env.PORT ?? 4188);

const mime = new Map([
  [".html", "text/html; charset=utf-8"],
  [".js", "text/javascript; charset=utf-8"],
  [".mjs", "text/javascript; charset=utf-8"],
  [".css", "text/css; charset=utf-8"],
  [".json", "application/json; charset=utf-8"],
  [".svg", "image/svg+xml"],
  [".png", "image/png"],
  [".ico", "image/x-icon"],
  [".txt", "text/plain; charset=utf-8"]
]);
const compressible = new Set([".html", ".js", ".mjs", ".css", ".json", ".svg", ".txt"]);

function safePath(pathname) {
  const decoded = decodeURIComponent(pathname.split("?")[0] ?? "/");
  const path = decoded === "/" ? "/index.html" : decoded;
  const absolute = resolve(root, `.${path}`);
  if (absolute !== root && !absolute.startsWith(`${root}${sep}`)) return null;
  return absolute;
}

function cacheControl(pathname) {
  if (pathname === "/sw.js") return "no-cache";
  if (pathname === "/index.html" || pathname === "/") return "no-cache";
  if (pathname.startsWith("/data/")) return "no-cache";
  if (pathname.startsWith("/assets/")) return "public, max-age=31536000, immutable";
  return "public, max-age=300";
}

createServer(async (request, response) => {
  if (request.url === "/__health") {
    response.writeHead(200, { "content-type": "text/plain; charset=utf-8" });
    response.end("ok\n");
    return;
  }

  const pathname = (request.url ?? "/").split("?")[0] ?? "/";
  const file = safePath(pathname);
  if (!file) {
    response.writeHead(400, { "content-type": "text/plain; charset=utf-8" });
    response.end("bad request\n");
    return;
  }

  let fileStat;
  try {
    fileStat = await stat(file);
  } catch {
    response.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
    response.end("not found\n");
    return;
  }

  if (!fileStat.isFile()) {
    response.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
    response.end("not found\n");
    return;
  }

  const extension = extname(file).toLowerCase();
  const headers = {
    "content-type": mime.get(extension) ?? "application/octet-stream",
    "cache-control": cacheControl(pathname),
    "x-content-type-options": "nosniff",
    vary: "Accept-Encoding"
  };
  const acceptEncoding = request.headers["accept-encoding"] ?? "";
  const wantsBrotli = /\bbr\b/.test(acceptEncoding);
  const wantsGzip = /\bgzip\b/.test(acceptEncoding);
  if (compressible.has(extension) && fileStat.size > 1024 && (wantsBrotli || wantsGzip)) {
    const chunks = [];
    for await (const chunk of createReadStream(file)) chunks.push(chunk);
    const source = Buffer.concat(chunks);
    const body = wantsBrotli ? brotliCompressSync(source) : gzipSync(source);
    headers["content-encoding"] = wantsBrotli ? "br" : "gzip";
    headers["content-length"] = String(body.length);
    response.writeHead(200, headers);
    if (request.method === "HEAD") response.end();
    else response.end(body);
    return;
  }

  headers["content-length"] = String(fileStat.size);
  response.writeHead(200, headers);
  if (request.method === "HEAD") response.end();
  else createReadStream(file).pipe(response);
}).listen(port, "127.0.0.1", () => {
  console.log(`ski operations board: http://127.0.0.1:${port}/ (root ${root})`);
});
