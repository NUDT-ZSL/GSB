// 本地静态服务：托管 Vite 构建产物 dist（含 public 复制进去的 data/ 与 icons/）。
// 用法：node scripts/server.mjs [--port=46120] [--root=dist]
import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { existsSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { dirname, join, normalize, resolve, extname } from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = dirname(fileURLToPath(import.meta.url));
const projectRoot = resolve(scriptDir, "..");

function parseArgs(argv) {
  const args = { port: Number(process.env.PORT ?? 46120), root: "dist", host: "127.0.0.1" };
  for (const arg of argv.slice(2)) {
    if (arg.startsWith("--port=")) args.port = Number(arg.split("=")[1]);
    else if (arg.startsWith("--root=")) args.root = arg.split("=")[1];
    else if (arg.startsWith("--host=")) args.host = arg.split("=")[1];
    else if (arg === "--port") args.port = Number(argv[argv.indexOf(arg) + 1]);
  }
  return args;
}

const args = parseArgs(process.argv);
const rootDir = resolve(projectRoot, args.root);

const MIME = new Map([
  [".html", "text/html; charset=utf-8"],
  [".js", "text/javascript; charset=utf-8"],
  [".mjs", "text/javascript; charset=utf-8"],
  [".css", "text/css; charset=utf-8"],
  [".json", "application/json; charset=utf-8"],
  [".svg", "image/svg+xml; charset=utf-8"],
  [".png", "image/png"],
  [".jpg", "image/jpeg"],
  [".jpeg", "image/jpeg"],
  [".webp", "image/webp"],
  [".gif", "image/gif"],
  [".ico", "image/x-icon"],
  [".woff", "font/woff"],
  [".woff2", "font/woff2"],
  [".ttf", "font/ttf"],
  [".otf", "font/otf"],
  [".map", "application/json; charset=utf-8"],
  [".txt", "text/plain; charset=utf-8"]
]);

function safeResolve(urlPath) {
  const decoded = decodeURIComponent(urlPath.split("?")[0]);
  const normalized = normalize(decoded).replace(/^(\.\.[/\\])+/, "");
  const target = resolve(rootDir, "." + normalized);
  if (target !== rootDir && !target.startsWith(rootDir + "/")) return null;
  return target;
}

const server = createServer(async (request, response) => {
  const url = request.url ?? "/";
  if (url.split("?")[0] === "/__health") {
    response.writeHead(200, { "content-type": "application/json" });
    response.end(JSON.stringify({ ok: true, root: rootDir, pid: process.pid }));
    return;
  }
  if (request.method !== "GET" && request.method !== "HEAD") {
    response.writeHead(405);
    response.end("method not allowed");
    return;
  }

  let filePath = safeResolve(url);
  if (!filePath) {
    response.writeHead(403);
    response.end("forbidden");
    return;
  }

  try {
    const info = await stat(filePath);
    if (info.isDirectory()) {
      filePath = join(filePath, "index.html");
    }
  } catch {
    // 不存在的资源（例如刻意缺失的图标）按 404 返回，供失败标识验收。
    response.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
    response.end(`404 Not Found: ${url.split("?")[0]}`);
    console.log(`[server] 404 ${request.method} ${url}`);
    return;
  }

  if (!existsSync(filePath)) {
    response.writeHead(404);
    response.end("not found");
    return;
  }

  const extension = extname(filePath).toLowerCase();
  const contentType = MIME.get(extension) ?? "application/octet-stream";
  const headers = { "content-type": contentType };
  if (filePath.includes(`${join("assets", "")}`) || filePath.includes("/assets/")) {
    headers["cache-control"] = "public, max-age=31536000, immutable";
  } else if (filePath.includes(`${join("icons", "")}`) || filePath.includes("/icons/")) {
    headers["cache-control"] = "public, max-age=3600";
  } else if (filePath.includes(`${join("data", "")}`) || filePath.includes("/data/")) {
    headers["cache-control"] = "public, max-age=300";
  } else {
    headers["cache-control"] = "no-cache";
  }

  try {
    const rawBody = await readFile(filePath);
    const acceptEncoding = String(request.headers["accept-encoding"] ?? "");
    const compressible =
      /^(text\/|application\/(javascript|json|xml)|image\/svg\+xml)/.test(contentType) &&
      rawBody.length > 256 &&
      /\bgzip\b/.test(acceptEncoding);
    let body = rawBody;
    if (compressible) {
      body = gzipSync(rawBody, { level: 6 });
      headers["content-encoding"] = "gzip";
      headers.vary = "Accept-Encoding";
    }
    headers["content-length"] = body.length;
    response.writeHead(200, headers);
    response.end(request.method === "HEAD" ? undefined : body);
  } catch (error) {
    response.writeHead(500);
    response.end(String(error));
  }
});

server.listen(args.port, args.host, () => {
  console.log(`[server] 园林图纸工作台静态服务 http://${args.host}:${args.port} root=${rootDir}`);
});

function shutdown(signal) {
  console.log(`[server] 收到 ${signal}，关闭静态服务`);
  try {
    server.closeAllConnections?.();
  } catch {
    // 旧版 Node 无此方法时忽略。
  }
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 1000).unref();
}
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => shutdown(signal));
}
