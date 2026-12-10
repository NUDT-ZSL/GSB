import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const defaultRoot = path.resolve(__dirname, "../dist");

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".webp": "image/webp",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".svg": "image/svg+xml",
  ".woff2": "font/woff2",
  ".ttf": "font/ttf",
  ".ico": "image/x-icon",
  ".txt": "text/plain; charset=utf-8",
};

function parseArgs(argv) {
  const args = { port: Number(process.env.PORT ?? 43165), root: defaultRoot, log: "", host: "127.0.0.1" };
  for (let index = 2; index < argv.length; index += 1) {
    const key = argv[index];
    const value = argv[index + 1];
    if (key === "--port") { args.port = Number(value); index += 1; }
    else if (key === "--root") { args.root = path.resolve(value); index += 1; }
    else if (key === "--log") { args.log = value; index += 1; }
    else if (key === "--host") { args.host = value; index += 1; }
  }
  return args;
}

export function createStaticServer(options = {}) {
  const root = path.resolve(options.root ?? defaultRoot);
  const logPath = options.logPath ? path.resolve(options.logPath) : "";
  let buildId = "unknown";
  try {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, "build-manifest.json"), "utf8"));
    buildId = manifest.buildId;
  } catch {
    buildId = "manifest-missing";
  }

  if (logPath) fs.mkdirSync(path.dirname(logPath), { recursive: true });

  const requests = [];
  const server = http.createServer((req, res) => {
    const started = process.hrtime.bigint();
    const requestUrl = new URL(req.url ?? "/", "http://127.0.0.1");
    let pathname = decodeURIComponent(requestUrl.pathname);
    if (pathname === "/") pathname = "/index.html";
    const safePath = path.normalize(path.join(root, pathname));
    if (!safePath.startsWith(root + path.sep) && safePath !== root) {
      res.writeHead(403, { "content-type": "text/plain; charset=utf-8" });
      res.end("forbidden");
      return;
    }

    fs.stat(safePath, (statError, stat) => {
      if (statError || !stat.isFile()) {
        res.writeHead(404, { "content-type": "text/plain; charset=utf-8", "x-build-id": buildId });
        res.end("not found");
        appendLog({ time: new Date().toISOString(), method: req.method, url: req.url, path: pathname, status: 404, bytes: 0, durationMs: Number(process.hrtime.bigint() - started) / 1e6 });
        return;
      }
      const ext = path.extname(safePath).toLowerCase();
      res.writeHead(200, {
        "content-type": MIME[ext] ?? "application/octet-stream",
        "content-length": stat.size,
        "cache-control": ext === ".html" || ext === ".json" ? "no-cache" : "public, max-age=3600",
        "x-content-type-options": "nosniff",
        "x-build-id": buildId,
      });
      res.on("finish", () => {
        appendLog({ time: new Date().toISOString(), method: req.method, url: req.url, path: pathname, status: 200, bytes: stat.size, durationMs: Number(process.hrtime.bigint() - started) / 1e6 });
      });
      fs.createReadStream(safePath).pipe(res);
    });

    function appendLog(record) {
      requests.push(record);
      if (logPath) fs.appendFileSync(logPath, `${JSON.stringify(record)}\n`, "utf8");
    }
  });

  return { server, requests, root, buildId };
}

const invokedPath = process.argv[1] ? path.resolve(process.argv[1]) : "";
if (invokedPath === __filename || import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  const args = parseArgs(process.argv);
  const { server, buildId } = createStaticServer({ root: args.root, logPath: args.log });
  server.listen(args.port, args.host, () => {
    const address = server.address();
    const actualPort = typeof address === "object" && address ? address.port : args.port;
    console.log(`static server ${buildId} listening on http://${args.host}:${actualPort} root=${args.root}`);
  });
}
