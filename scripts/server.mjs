import http from "node:http";
import fs from "node:fs/promises";
import fssync from "node:fs";
import path from "node:path";

const CONTENT_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml; charset=utf-8",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".txt": "text/plain; charset=utf-8",
};

function cacheControlFor(entry, relativePath) {
  if (entry?.cachePolicy === "immutable") {
    return "public, max-age=31536000, immutable";
  }
  if (entry?.cachePolicy === "revalidate") return "no-cache";
  if (/\.[a-f0-9]{12}\.(?:js|css|json|svg|png)$/.test(relativePath)) {
    return "public, max-age=31536000, immutable";
  }
  return "no-cache";
}

export async function createStaticServer({ root, host = "127.0.0.1", port = 0, logger = console, onRequest = null }) {
  const rootPath = path.resolve(root);
  let indexCache = { mtimeMs: -1, data: {} };

  async function loadAssetIndex() {
    const indexPath = path.join(rootPath, "asset-index.json");
    try {
      const stat = await fs.stat(indexPath);
      if (stat.mtimeMs !== indexCache.mtimeMs) {
        const raw = await fs.readFile(indexPath, "utf8");
        indexCache = { mtimeMs: stat.mtimeMs, data: JSON.parse(raw) };
      }
    } catch {
      indexCache = { mtimeMs: 0, data: {} };
    }
    return indexCache.data;
  }

  function sendError(response, status, message) {
    if (response.headersSent) {
      response.destroy();
      return;
    }
    response.writeHead(status, {
      "content-type": "text/plain; charset=utf-8",
      "cache-control": "no-store",
    });
    response.end(`${status} ${message}\n`);
  }

  const server = http.createServer((request, response) => {
    void handleRequest(request, response);
  });

  async function handleRequest(request, response) {
    try {
      const emitRequestEvent = (event) => {
        try {
          onRequest?.({ at: new Date().toISOString(), ...event });
        } catch {
          // observer callback failures must not affect serving
        }
      };
      const requestUrl = new URL(request.url ?? "/", `http://${host}:${port}`);
      let pathname = decodeURIComponent(requestUrl.pathname);
      if (pathname === "/") pathname = "/index.html";
      if (process.env.GEO_DEBUG_HTTP === "1") {
        console.error(
          `[http-debug] ${request.method} ${pathname} inm=${request.headers["if-none-match"] ?? "-"} ims=${request.headers["if-modified-since"] ?? "-"}`,
        );
      }

      const filePath = path.resolve(rootPath, `.${pathname}`);
      if (filePath !== rootPath && !filePath.startsWith(rootPath + path.sep)) {
        sendError(response, 403, "Forbidden");
        return;
      }

      let stat;
      try {
        stat = await fs.stat(filePath);
      } catch {
        sendError(response, 404, "Not found");
        return;
      }
      if (!stat.isFile()) {
        sendError(response, 404, "Not a file");
        return;
      }

      const relativePath = path.relative(rootPath, filePath).split(path.sep).join("/");
      const assetIndex = await loadAssetIndex();
      const entry = assetIndex[relativePath];
      const extension = path.extname(relativePath).toLowerCase();
      const etag = entry?.etag ?? `"${stat.size}-${Math.round(stat.mtimeMs)}"`;
      const cacheControl = cacheControlFor(entry, relativePath);
      const lastModified = stat.mtime.toUTCString();

      const baseHeaders = {
        "content-type": CONTENT_TYPES[extension] ?? "application/octet-stream",
        "cache-control": cacheControl,
        etag,
        "last-modified": lastModified,
        "x-content-type-options": "nosniff",
        "x-asset-sha256": entry?.sha256 ?? "",
        "x-resource-id": entry?.resourceId ?? "",
        "x-business-id": entry?.businessId ?? "",
        "x-release-version": entry?.releaseVersion ?? "",
      };

      const ifNoneMatch = request.headers["if-none-match"];
      if (ifNoneMatch && (ifNoneMatch.includes(etag) || ifNoneMatch.trim() === "*")) {
        if (process.env.GEO_DEBUG_HTTP === "1") console.error(`[http-debug] ${pathname} -> 304 INM match`);
        emitRequestEvent({
          method: request.method,
          path: pathname,
          status: 304,
          outcome: "not-modified",
          conditional: true,
          bytes: 0,
        });
        response.writeHead(304, { ...baseHeaders, "content-length": "0" });
        response.end();
        return;
      }

      const ifModifiedSince = request.headers["if-modified-since"];
      if (!ifNoneMatch && ifModifiedSince) {
        const modifiedSince = Date.parse(ifModifiedSince);
        if (Number.isFinite(modifiedSince) && stat.mtimeMs <= modifiedSince + 1000) {
          if (process.env.GEO_DEBUG_HTTP === "1") console.error(`[http-debug] ${pathname} -> 304 IMS match`);
          emitRequestEvent({
            method: request.method,
            path: pathname,
            status: 304,
            outcome: "not-modified",
            conditional: true,
            bytes: 0,
          });
          response.writeHead(304, { ...baseHeaders, "content-length": "0" });
          response.end();
          return;
        }
      }

      response.writeHead(200, {
        ...baseHeaders,
        "content-length": String(stat.size),
      });
      emitRequestEvent({
        method: request.method,
        path: pathname,
        status: 200,
        outcome: request.headers["if-none-match"] || request.headers["if-modified-since"] ? "changed-after-conditional" : "full",
        conditional: Boolean(request.headers["if-none-match"] || request.headers["if-modified-since"]),
        bytes: stat.size,
      });
      const stream = fssync.createReadStream(filePath);
      stream.on("error", () => sendError(response, 500, "Read error"));
      stream.pipe(response);
    } catch (error) {
      logger.error?.("[server] request failed", error);
      sendError(response, 500, "Internal error");
    }
  }

  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, host, resolve);
  });
  const address = server.address();
  const actualPort = typeof address === "object" && address ? address.port : port;

  return {
    server,
    host,
    port: actualPort,
    baseUrl: `http://${host}:${actualPort}`,
    async close() {
      await new Promise((resolve) => server.close(resolve));
    },
  };
}

function parseCliArgs(argv) {
  const options = { root: path.join(process.cwd(), "dist", "active"), host: "127.0.0.1", port: 4173 };
  for (let index = 2; index < argv.length; index += 1) {
    const argument = argv[index];
    if (argument === "--root") options.root = argv[++index];
    else if (argument === "--port") options.port = Number(argv[++index]);
    else if (argument === "--host") options.host = argv[++index];
  }
  return options;
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const options = parseCliArgs(process.argv);
  const server = await createStaticServer(options);
  console.log(`[server] serving ${options.root} at ${server.baseUrl}`);
  const shutdown = async () => {
    await server.close();
    process.exit(0);
  };
  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);
}
