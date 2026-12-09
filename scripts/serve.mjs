import { createServer } from "node:http";
import { createReadStream, existsSync, statSync } from "node:fs";
import { mkdirSync, appendFileSync } from "node:fs";
import { dirname, extname, resolve, normalize, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(process.cwd(), process.argv[2] ?? "dist");
const port = Number(process.argv[3] ?? process.env.PORT ?? 4173);
const logPath = process.argv[4] ? resolve(process.cwd(), process.argv[4]) : undefined;
const host = process.env.HOST ?? "127.0.0.1";

if (logPath) mkdirSync(dirname(logPath), { recursive: true });

const mimeTypes = new Map([
  [".html", "text/html; charset=utf-8"],
  [".js", "text/javascript; charset=utf-8"],
  [".mjs", "text/javascript; charset=utf-8"],
  [".css", "text/css; charset=utf-8"],
  [".json", "application/json; charset=utf-8"],
  [".jsonl", "application/x-jsonlines; charset=utf-8"],
  [".ttf", "font/ttf"],
  [".otf", "font/otf"],
  [".png", "image/png"],
  [".jpg", "image/jpeg"],
  [".svg", "image/svg+xml"],
  [".ico", "image/x-icon"],
  [".txt", "text/plain; charset=utf-8"],
  [".map", "application/json; charset=utf-8"]
]);

function logEvent(event) {
  if (!logPath) return;
  appendFileSync(logPath, `${JSON.stringify({ at: new Date().toISOString(), ...event })}\n`, "utf8");
}

function safePath(urlPathname) {
  const decoded = decodeURIComponent(urlPathname.split("?")[0]);
  const normalized = normalize(decoded).replace(/^(\.\.[/\\])+/, "");
  let filePath = join(root, normalized);
  if (!filePath.startsWith(root)) return undefined;
  if (existsSync(filePath) && statSync(filePath).isDirectory()) {
    filePath = join(filePath, "index.html");
  }
  return filePath;
}

const server = createServer((request, response) => {
  const started = performance.now();
  const url = new URL(request.url ?? "/", `http://${host}:${port}`);
  if (url.pathname === "/healthz") {
    response.writeHead(200, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
    response.end(JSON.stringify({ ok: true, root, port, pid: process.pid }));
    logEvent({ method: request.method, path: url.pathname, status: 200, bytes: 0, durationMs: 0 });
    return;
  }

  if (request.method !== "GET" && request.method !== "HEAD") {
    response.writeHead(405, { "content-type": "text/plain; charset=utf-8" });
    response.end("Method Not Allowed");
    logEvent({ method: request.method, path: url.pathname, status: 405, durationMs: Number((performance.now() - started).toFixed(3)) });
    return;
  }

  const filePath = safePath(url.pathname);
  if (!filePath || !existsSync(filePath) || !statSync(filePath).isFile()) {
    response.writeHead(404, { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" });
    response.end("Not Found");
    logEvent({ method: request.method, path: url.pathname, status: 404, durationMs: Number((performance.now() - started).toFixed(3)) });
    return;
  }

  const ext = extname(filePath).toLowerCase();
  const contentType = mimeTypes.get(ext) ?? "application/octet-stream";
  const bytes = statSync(filePath).size;
  response.writeHead(200, {
    "content-type": contentType,
    "content-length": bytes,
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer"
  });
  if (request.method === "HEAD") {
    response.end();
  } else {
    const stream = createReadStream(filePath);
    stream.on("error", (error) => {
      response.destroy(error);
    });
    stream.pipe(response);
  }
  response.on("finish", () => {
    logEvent({
      method: request.method,
      path: url.pathname,
      status: 200,
      bytes,
      contentType,
      durationMs: Number((performance.now() - started).toFixed(3))
    });
  });
});

server.listen(port, host, () => {
  console.log(`poster static server http://${host}:${port}/ root=${root} log=${logPath ?? "disabled"}`);
});

function shutdown(signal) {
  console.log(`static server received ${signal}, closing`);
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 1000).unref();
}

process.on("SIGINT", () => shutdown("SIGINT"));
process.on("SIGTERM", () => shutdown("SIGTERM"));
