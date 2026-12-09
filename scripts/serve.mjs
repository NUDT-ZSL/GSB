#!/usr/bin/env node
// 排程构建的本地静态托管服务：
//  - 托管 dist/（Vite 产物），history 路由回退到 index.html
//  - /data/windows.*.jsonl 支持 ?burst=large|small 的分块到达模拟（规模扩展场景）
//  - 每个请求/突发块输出一行 JSON 事件到 stdout，供审计账目交叉核对
import { createServer } from "node:http";
import { createReadStream, readFileSync, statSync } from "node:fs";
import { resolve, join, normalize, extname } from "node:path";
import { fileURLToPath } from "node:url";
import { dirname } from "node:path";
import { gzipSync } from "node:zlib";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const DIST = resolve(ROOT, "dist");
const PORT = Number(process.env.PORT ?? 4319);
const HOST = process.env.HOST ?? "127.0.0.1";
const BURST_GROUP_SIZE = Number(process.env.BURST_GROUP_SIZE ?? 12);
const BURST_GAP_MS = Number(process.env.BURST_GAP_MS ?? 140);

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".jsonl": "application/x-ndjson; charset=utf-8",
  ".svg": "image/svg+xml; charset=utf-8",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
};

function emit(event) {
  process.stdout.write(JSON.stringify({ ts: Date.now(), ...event }) + "\n");
}

const sleep = (ms) => new Promise((resolveSleep) => setTimeout(resolveSleep, ms));

const COMPRESSIBLE = new Set([".html", ".js", ".mjs", ".css", ".json", ".svg"]);
const gzipCache = new Map();

function gzipBuffer(filePath) {
  const stat = statSync(filePath);
  const cached = gzipCache.get(filePath);
  if (cached && cached.mtimeMs === stat.mtimeMs) return cached.buffer;
  const buffer = readFileSync(filePath);
  const compressed = gzipSync(buffer, { level: 6 });
  gzipCache.set(filePath, { mtimeMs: stat.mtimeMs, buffer: compressed });
  return compressed;
}

function safeDistPath(pathname) {
  const decoded = decodeURIComponent(pathname);
  const normalized = normalize(join(DIST, decoded));
  if (!normalized.startsWith(DIST)) return null;
  return normalized;
}

function sendFile(res, filePath, options = {}) {
  const status = options.status ?? 200;
  const acceptEncoding = options.acceptEncoding ?? "";
  const extraHeaders = options.extraHeaders ?? {};
  let stat;
  try {
    stat = statSync(filePath);
  } catch {
    return false;
  }
  if (!stat.isFile()) return false;
  const ext = extname(filePath).toLowerCase();
  const contentType = MIME[ext] ?? "application/octet-stream";
  const cacheControl = filePath.includes(`${join("assets")}${join("/")}`)
    ? "public, max-age=31536000, immutable"
    : "no-cache";
  if (COMPRESSIBLE.has(ext) && acceptEncoding.includes("gzip")) {
    const compressed = gzipBuffer(filePath);
    res.writeHead(status, {
      "Content-Type": contentType,
      "Content-Length": compressed.length,
      "Content-Encoding": "gzip",
      Vary: "Accept-Encoding",
      "Cache-Control": cacheControl,
      ...extraHeaders,
    });
    res.end(compressed);
    return true;
  }
  res.writeHead(status, {
    "Content-Type": contentType,
    "Content-Length": stat.size,
    Vary: "Accept-Encoding",
    "Cache-Control": cacheControl,
    ...extraHeaders,
  });
  const stream = createReadStream(filePath);
  stream.on("error", () => {
    if (!res.headersSent) res.writeHead(500);
    res.end();
  });
  stream.pipe(res);
  return true;
}

async function serveFeedWithBurst(req, res, filePath, burst) {
  const raw = readFileSync(filePath, "utf8");
  const lines = raw.split("\n").filter((line) => line.trim().length > 0);
  res.writeHead(200, {
    "Content-Type": MIME[".jsonl"],
    "Cache-Control": "no-cache",
    "X-Feed-Records": String(lines.length),
    "X-Feed-Delivery": burst === "large" ? `burst-${BURST_GROUP_SIZE}` : burst === "small" ? "per-line" : "whole",
  });

  if (burst === "large") {
    let groupIndex = 0;
    for (let i = 0; i < lines.length; i += BURST_GROUP_SIZE) {
      const group = lines.slice(i, i + BURST_GROUP_SIZE);
      const payload = group.join("\n") + "\n";
      const bytes = Buffer.byteLength(payload, "utf8");
      res.write(payload);
      emit({ ev: "chunk", url: req.url, mode: "large", group: groupIndex, records: group.length, bytes });
      groupIndex += 1;
      if (i + BURST_GROUP_SIZE < lines.length) await sleep(BURST_GAP_MS);
    }
  } else if (burst === "small") {
    for (const line of lines) {
      const payload = line + "\n";
      res.write(payload);
      emit({ ev: "chunk", url: req.url, mode: "small", bytes: Buffer.byteLength(payload, "utf8") });
      await sleep(8);
    }
  } else {
    res.write(raw);
    emit({ ev: "chunk", url: req.url, mode: "whole", bytes: Buffer.byteLength(raw, "utf8"), records: lines.length });
  }
  res.end();
  emit({ ev: "response", method: req.method, url: req.url, status: 200, bytes: Buffer.byteLength(raw, "utf8") });
}

const server = createServer(async (req, res) => {
  const requestUrl = new URL(req.url ?? "/", `http://${HOST}:${PORT}`);
  const pathname = requestUrl.pathname;
  const burst = requestUrl.searchParams.get("burst");

  try {
    if (pathname.startsWith("/data/windows.") && pathname.endsWith(".jsonl")) {
      const filePath = safeDistPath(pathname);
      if (filePath && exists(filePath)) {
        await serveFeedWithBurst(req, res, filePath, burst === "large" || burst === "small" ? burst : "off");
        return;
      }
    }

    const filePath = safeDistPath(pathname);
    if (filePath && exists(filePath) && statSync(filePath).isFile()) {
      const served = sendFile(res, filePath, { acceptEncoding: req.headers["accept-encoding"] ?? "" });
      if (served) {
        emit({ ev: "response", method: req.method, url: req.url, status: 200 });
        return;
      }
    }

    // history 路由回退：非资源路径一律返回 index.html
    if (req.method === "GET" && !pathname.startsWith("/data/") && !pathname.startsWith("/assets/")) {
      const indexPath = resolve(DIST, "index.html");
      if (exists(indexPath)) {
        sendFile(res, indexPath, { acceptEncoding: req.headers["accept-encoding"] ?? "" });
        emit({ ev: "response", method: req.method, url: req.url, status: 200, fallback: true });
        return;
      }
    }

    res.writeHead(404, { "Content-Type": "application/json; charset=utf-8" });
    res.end(JSON.stringify({ error: "not found", path: pathname }));
    emit({ ev: "response", method: req.method, url: req.url, status: 404 });
  } catch (error) {
    emit({ ev: "error", url: req.url, message: String(error) });
    if (!res.headersSent) res.writeHead(500, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ error: String(error) }));
  }
});

function exists(path) {
  try {
    statSync(path);
    return true;
  } catch {
    return false;
  }
}

server.listen(PORT, HOST, () => {
  emit({ ev: "listening", host: HOST, port: PORT, dist: DIST });
});

const shutdown = () => {
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 1000).unref();
};
process.on("SIGTERM", shutdown);
process.on("SIGINT", shutdown);
