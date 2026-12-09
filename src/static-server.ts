import { createHash } from "node:crypto";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { readFileSync, statSync } from "node:fs";
import { extname, resolve, sep } from "node:path";

export interface ServedRecord {
  pathname: string;
  status: number;
  sha256: string | null;
  bytes: number;
}

export interface StaticHost {
  origin: string;
  records: ServedRecord[];
  latestRecord(pathname: string): ServedRecord | undefined;
  close(): Promise<void>;
}

const MIME: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
};

export async function startStaticHost(distDir: string): Promise<StaticHost> {
  const root = resolve(distDir);
  const records: ServedRecord[] = [];
  const server = createServer((request, response) => {
    serveRequest(root, records, request, response);
  });

  await new Promise<void>((resolveListen, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolveListen());
  });
  const address = server.address();
  if (!address || typeof address === "string") {
    throw new Error("Unable to bind local static host");
  }
  const origin = `http://127.0.0.1:${address.port}`;
  return {
    origin,
    records,
    latestRecord(pathname: string) {
      for (let index = records.length - 1; index >= 0; index -= 1) {
        const record = records[index];
        if (record?.pathname === pathname) {
          return record;
        }
      }
      return undefined;
    },
    async close() {
      await new Promise<void>((resolveClose, reject) => {
        server.close((error) => (error ? reject(error) : resolveClose()));
      });
    },
  };
}

function serveRequest(
  root: string,
  records: ServedRecord[],
  request: IncomingMessage,
  response: ServerResponse,
): void {
  const method = request.method ?? "GET";
  if (method !== "GET" && method !== "HEAD") {
    response.writeHead(405, { allow: "GET, HEAD" });
    response.end();
    records.push({
      pathname: request.url ?? "",
      status: 405,
      sha256: null,
      bytes: 0,
    });
    return;
  }

  let pathname = "/";
  try {
    pathname = decodeURIComponent(new URL(request.url ?? "/", "http://local").pathname);
  } catch {
    response.writeHead(400);
    response.end("Bad request");
    return;
  }
  if (pathname === "/") {
    pathname = "/index.html";
  }
  const absolute = resolve(root, `.${pathname}`);
  if (!absolute.startsWith(`${root}${sep}`) && absolute !== root) {
    response.writeHead(403);
    response.end("Forbidden");
    return;
  }

  let bytes: Buffer;
  try {
    if (!statSync(absolute).isFile()) {
      throw new Error("Not a file");
    }
    bytes = readFileSync(absolute);
  } catch {
    response.writeHead(404, {
      "content-type": "text/plain; charset=utf-8",
      "x-content-type-options": "nosniff",
    });
    response.end("Not found");
    records.push({ pathname, status: 404, sha256: null, bytes: 0 });
    return;
  }

  const sha = createHash("sha256").update(bytes).digest("hex");
  response.writeHead(200, {
    "content-type": MIME[extname(absolute)] ?? "application/octet-stream",
    "content-length": String(bytes.length),
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
  });
  if (method === "HEAD") {
    response.end();
  } else {
    response.end(bytes);
  }
  records.push({ pathname, status: 200, sha256: sha, bytes: bytes.length });
}
