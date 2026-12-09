import { createReadStream, existsSync, statSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { extname, resolve } from "node:path";

const MIME: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".svg": "image/svg+xml",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".jsonl": "application/x-ndjson; charset=utf-8",
  ".png": "image/png",
  ".txt": "text/plain; charset=utf-8",
  ".md": "text/markdown; charset=utf-8",
};

const HEADERS = {
  "Content-Security-Policy":
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'none'; script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "Cache-Control": "no-store",
};

export interface StaticServer {
  baseUrl: string;
  port: number;
  server: Server;
  close: () => Promise<void>;
}

export async function startStaticServer(
  root: string,
  port = 0,
): Promise<StaticServer> {
  const server = createServer((request, response) => {
    try {
      const requestUrl = new URL(request.url ?? "/", "http://127.0.0.1");
      let pathname = decodeURIComponent(requestUrl.pathname);
      if (pathname === "/") {
        pathname = "/index.html";
      }
      if (!pathname.startsWith("/") || pathname.includes("\0")) {
        response.writeHead(400, HEADERS);
        response.end("bad request");
        return;
      }
      let filePath = resolve(root, `.${pathname}`);
      if (!filePath.startsWith(`${resolve(root)}/`) && filePath !== resolve(root)) {
        response.writeHead(403, HEADERS);
        response.end("forbidden");
        return;
      }
      if (!existsSync(filePath)) {
        response.writeHead(404, { ...HEADERS, "Content-Type": "text/plain" });
        response.end("not found");
        return;
      }
      if (statSync(filePath).isDirectory()) {
        filePath = resolve(filePath, "index.html");
        if (!existsSync(filePath)) {
          response.writeHead(404, { ...HEADERS, "Content-Type": "text/plain" });
          response.end("not found");
          return;
        }
      }
      response.writeHead(200, {
        ...HEADERS,
        "Content-Type": MIME[extname(filePath)] ?? "application/octet-stream",
        "Content-Length": statSync(filePath).size,
      });
      createReadStream(filePath).pipe(response);
    } catch {
      response.writeHead(500, HEADERS);
      response.end("server error");
    }
  });
  await new Promise<void>((resolvePromise) => {
    server.listen(port, "127.0.0.1", () => resolvePromise());
  });
  const address = server.address();
  if (!address || typeof address === "string") {
    throw new Error("static server did not bind to a TCP port");
  }
  return {
    baseUrl: `http://127.0.0.1:${address.port}`,
    port: address.port,
    server,
    close: async () => {
      await new Promise<void>((resolvePromise, reject) =>
        server.close((error) =>
          error ? reject(error) : resolvePromise(),
        ),
      );
    },
  };
}
