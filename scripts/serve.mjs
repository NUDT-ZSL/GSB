import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { existsSync } from "node:fs";
import { extname, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const scriptPath = fileURLToPath(import.meta.url);
const scriptDir = resolve(scriptPath, "..");
const args = process.argv.slice(2);
const portArg = args.find((arg) => arg.startsWith("--port="));
const rootArg = args.find((arg) => arg.startsWith("--root="));
const port = Number(portArg?.split("=")[1] ?? process.env.PORT ?? 4187);
const rootInput = rootArg?.split("=")[1] ?? "../dist";
const root = rootArg ? resolve(process.cwd(), rootInput) : resolve(scriptDir, "..", "dist");

const mimeTypes = new Map([
  [".html", "text/html; charset=utf-8"],
  [".js", "text/javascript; charset=utf-8"],
  [".mjs", "text/javascript; charset=utf-8"],
  [".css", "text/css; charset=utf-8"],
  [".json", "application/json; charset=utf-8"],
  [".svg", "image/svg+xml"],
  [".png", "image/png"],
  [".jpg", "image/jpeg"],
  [".webp", "image/webp"],
  [".ico", "image/x-icon"],
  [".woff2", "font/woff2"],
  [".txt", "text/plain; charset=utf-8"],
]);

function safePath(urlPathname) {
  const decoded = decodeURIComponent(urlPathname.split("?")[0] ?? "/");
  const normalized = normalize(join(root, decoded));
  if (normalized !== root && !normalized.startsWith(`${root}${process.platform === "win32" ? "\\" : "/"}`)) {
    return null;
  }
  return normalized;
}

const server = createServer(async (request, response) => {
  const url = request.url ?? "/";
  if (url.split("?")[0] === "/__health") {
    response.writeHead(200, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
    response.end(JSON.stringify({ ok: true, root }));
    return;
  }

  let filePath = safePath(url);
  if (!filePath) {
    response.writeHead(403);
    response.end("Forbidden");
    return;
  }

  try {
    const info = await stat(filePath);
    if (info.isDirectory()) filePath = join(filePath, "index.html");
    if (!existsSync(filePath)) filePath = join(root, "index.html");
    const body = await readFile(filePath);
    const extension = extname(filePath).toLowerCase();
    const headers = {
      "content-type": mimeTypes.get(extension) ?? "application/octet-stream",
      "x-content-type-options": "nosniff",
    };
    if (filePath.startsWith(join(root, "assets"))) {
      headers["cache-control"] = "public, max-age=31536000, immutable";
    } else if (extension === ".html") {
      headers["cache-control"] = "no-cache";
    }
    response.writeHead(200, headers);
    response.end(body);
  } catch (error) {
    response.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
    response.end(`Not found: ${String(error)}`);
  }
});

server.listen(port, "127.0.0.1", () => {
  console.log(`[roast-serve] http://127.0.0.1:${port}/ root=${root}`);
});

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    server.close(() => process.exit(0));
  });
}
