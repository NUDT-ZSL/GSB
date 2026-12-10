import { createReadStream } from "node:fs";
import { stat } from "node:fs/promises";
import { createServer } from "node:http";
import { extname, join, normalize, resolve } from "node:path";
import { createGzip } from "node:zlib";

const CONTENT_TYPES = new Map([
  [".html", "text/html; charset=utf-8"],
  [".js", "text/javascript; charset=utf-8"],
  [".css", "text/css; charset=utf-8"],
  [".json", "application/json; charset=utf-8"],
  [".svg", "image/svg+xml"],
  [".txt", "text/plain; charset=utf-8"],
  [".png", "image/png"],
  [".woff2", "font/woff2"],
  [".map", "application/json; charset=utf-8"]
]);

function safePath(root, requestPath) {
  const pathname = decodeURIComponent(new URL(requestPath, "http://localhost").pathname);
  const normalized = normalize(pathname).replace(/^(\.\.(\/|\\|$))+/, "");
  if (pathname === "/") return join(root, "index.html");
  return join(root, normalized);
}

export async function createStaticServer(rootDirectory, port = 0) {
  const root = resolve(rootDirectory);
  const server = createServer(async (request, response) => {
    try {
      if (request.method !== "GET" && request.method !== "HEAD") {
        response.writeHead(405, { Allow: "GET, HEAD" });
        response.end("Method Not Allowed");
        return;
      }
      let filePath = safePath(root, request.url ?? "/");
      const fileStat = await stat(filePath).catch(() => null);
      if (!fileStat?.isFile()) {
        response.writeHead(404, { "Cache-Control": "no-store" });
        response.end("Not Found");
        return;
      }

      const contentType = CONTENT_TYPES.get(extname(filePath)) ?? "application/octet-stream";
      const compressed = /text|javascript|json|svg/.test(contentType) && /gzip/.test(request.headers["accept-encoding"] ?? "");
      const headers = {
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Content-Type": contentType,
        "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; font-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'",
        "Referrer-Policy": "same-origin",
        "X-Content-Type-Options": "nosniff"
      };
      if (compressed) {
        headers["Content-Encoding"] = "gzip";
        headers["Vary"] = "Accept-Encoding";
      }
      response.writeHead(200, headers);
      if (request.method === "HEAD") {
        response.end();
        return;
      }
      const stream = createReadStream(filePath);
      if (compressed) stream.pipe(createGzip()).pipe(response);
      else stream.pipe(response);
    } catch {
      response.writeHead(500, { "Cache-Control": "no-store" });
      response.end("Internal Server Error");
    }
  });

  await new Promise((resolvePromise, rejectPromise) => {
    server.once("error", rejectPromise);
    server.listen(port, "127.0.0.1", () => resolvePromise());
  });
  const address = server.address();
  const actualPort = typeof address === "object" && address ? address.port : port;
  return {
    server,
    url: `http://127.0.0.1:${actualPort}`,
    close: () => new Promise((resolvePromise, rejectPromise) => {
      server.close((error) => error ? rejectPromise(error) : resolvePromise());
    })
  };
}

if (process.argv[1] && resolve(process.argv[1]) === resolve(import.meta.filename)) {
  const root = resolve(process.argv[2] ?? "dist");
  const port = Number(process.env.PORT ?? 4173);
  const instance = await createStaticServer(root, port);
  console.log(`Serving ${root} at ${instance.url}`);
  process.on("SIGINT", async () => {
    await instance.close();
    process.exit(0);
  });
}
