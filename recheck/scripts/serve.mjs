import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootArg = process.argv[2] || "dist";
const port = Number(process.argv[3] || process.env.PORT || 46120);
const root = path.resolve(process.cwd(), rootArg);
const mime = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".woff2": "font/woff2",
  ".ttf": "font/ttf",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".txt": "text/plain; charset=utf-8",
};

function send(res, status, body, type = "application/json; charset=utf-8") {
  res.writeHead(status, {
    "content-type": type,
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
  });
  res.end(body);
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url || "/", "http://127.0.0.1");
  if (url.pathname === "/healthz") return send(res, 200, JSON.stringify({ ok: true, root }));
  const decoded = decodeURIComponent(url.pathname);
  const requested = path.normalize(path.join(root, decoded === "/" ? "index.html" : decoded));
  if (!requested.startsWith(root + path.sep) && requested !== root) {
    return send(res, 403, JSON.stringify({ error: "forbidden" }));
  }
  fs.stat(requested, (err, stat) => {
    if (err || !stat.isFile()) {
      const index = path.join(root, "index.html");
      return fs.readFile(index, (indexErr, data) => {
        if (indexErr) return send(res, 404, JSON.stringify({ error: "not found" }));
        send(res, 200, data, mime[".html"]);
      });
    }
    fs.readFile(requested, (readErr, data) => {
      if (readErr) return send(res, 500, JSON.stringify({ error: readErr.message }));
      send(res, 200, data, mime[path.extname(requested).toLowerCase()] || "application/octet-stream");
    });
  });
});

server.listen(port, "127.0.0.1", () => {
  console.log(`[serve] ${path.basename(root)} at http://127.0.0.1:${port} (root=${root})`);
});

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => server.close(() => process.exit(0)));
}
