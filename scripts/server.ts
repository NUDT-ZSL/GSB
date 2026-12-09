import http from "node:http";
import { randomUUID } from "node:crypto";
import { readFile, stat } from "node:fs/promises";
import path from "node:path";
import type { AddressInfo } from "node:net";
import type { DockZoneStatus } from "../src/types";

export interface NetworkShape {
  bandwidthMbps: number;
  rttMs: number;
}

export interface ServerLogEntry {
  requestId: string;
  startedAt: string;
  durationMs: number;
  method: string;
  url: string;
  pathname: string;
  status: number;
  bodyBytes: number;
  kind: string;
  tabIdHeader: string | null;
  bandwidthMbps: number;
  rttMs: number;
}

export interface WorkbenchServer {
  server: http.Server;
  port: number;
  baseUrl: string;
  logs: ServerLogEntry[];
  setShape: (shape: NetworkShape) => void;
  close: () => Promise<void>;
}

export interface CreateServerOptions {
  distDir?: string;
  port?: number;
  shape?: NetworkShape;
}

const projectRoot = process.cwd();
const DEFAULT_SHAPE: NetworkShape = { bandwidthMbps: 5, rttMs: 80 };
const MIME_TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml; charset=utf-8",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2"
};

const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

class GlobalTokenBucket {
  private rateBytesPerSecond: number;
  private tokens: number;
  private lastAt = performance.now();

  constructor(bandwidthMbps: number) {
    this.rateBytesPerSecond = (bandwidthMbps * 1_000_000) / 8;
    this.tokens = this.capacity();
  }

  private capacity(): number {
    return Math.max(1400, this.rateBytesPerSecond * 0.05);
  }

  setBandwidth(bandwidthMbps: number): void {
    this.rateBytesPerSecond = (bandwidthMbps * 1_000_000) / 8;
    this.tokens = Math.min(this.tokens, this.capacity());
  }

  async acquire(bytes: number): Promise<void> {
    while (true) {
      const now = performance.now();
      const elapsedSeconds = (now - this.lastAt) / 1000;
      this.lastAt = now;
      this.tokens = Math.min(this.capacity(), this.tokens + elapsedSeconds * this.rateBytesPerSecond);
      if (this.tokens >= bytes) {
        this.tokens -= bytes;
        return;
      }
      const waitMs = ((bytes - this.tokens) / this.rateBytesPerSecond) * 1000;
      await sleep(Math.max(1, waitMs));
    }
  }
}

function classifyPath(pathname: string): string {
  if (pathname.startsWith("/api/dock-status")) return "api-dock-refresh";
  if (pathname.startsWith("/api/")) return "api";
  if (pathname.startsWith("/data/traces/")) return "trajectory-result";
  if (pathname === "/data/batches.core.json") return "shared-batch-core";
  if (pathname.toLowerCase().includes("chart")) return "shared-chart-resource";
  if (pathname.startsWith("/assets/") && pathname.endsWith(".js")) return "entry-or-route-script";
  if (pathname.startsWith("/assets/") && pathname.endsWith(".css")) return "stylesheet";
  if (pathname === "/" || pathname === "/index.html") return "document";
  if (pathname.endsWith(".json")) return "json-data";
  return "static";
}

export async function createWorkbenchServer(options: CreateServerOptions = {}): Promise<WorkbenchServer> {
  const distRoot = path.resolve(options.distDir ?? path.join(projectRoot, "dist"));
  let shape: NetworkShape = { ...DEFAULT_SHAPE, ...options.shape };
  const bucket = new GlobalTokenBucket(shape.bandwidthMbps);
  const logs: ServerLogEntry[] = [];
  let buildInfoCache: Record<string, unknown> | null = null;

  const getBuildInfo = async (): Promise<Record<string, unknown> | null> => {
    if (buildInfoCache) return buildInfoCache;
    try {
      buildInfoCache = JSON.parse(await readFile(path.join(distRoot, "build-info.json"), "utf8")) as Record<string, unknown>;
      return buildInfoCache;
    } catch {
      return null;
    }
  };

  const sendBuffer = async (
    response: http.ServerResponse,
    buffer: Buffer,
    contentType: string,
    cacheControl: string,
    status = 200
  ): Promise<number> => {
    response.writeHead(status, {
      "Content-Type": contentType,
      "Content-Length": buffer.length,
      "Cache-Control": cacheControl
    });
    const chunkSize = 8192;
    for (let offset = 0; offset < buffer.length; offset += chunkSize) {
      const chunk = buffer.subarray(offset, Math.min(buffer.length, offset + chunkSize));
      await bucket.acquire(chunk.length);
      if (response.destroyed || response.writableEnded) return buffer.length;
      response.write(chunk);
    }
    response.end();
    return buffer.length;
  };

  const sendJson = async (response: http.ServerResponse, payload: unknown, status = 200): Promise<number> => {
    return sendBuffer(response, Buffer.from(JSON.stringify(payload), "utf8"), MIME_TYPES[".json"], "no-store", status);
  };

  const server = http.createServer((request, response) => {
    const requestId = randomUUID();
    const startedAtIso = new Date().toISOString();
    const startedAt = performance.now();
    const requestUrl = new URL(request.url ?? "/", "http://127.0.0.1");
    const pathname = decodeURIComponent(requestUrl.pathname);
    let status = 200;
    let bodyBytes = 0;
    let kind = classifyPath(pathname);
    const tabIdHeader = typeof request.headers["x-tab-id"] === "string" ? request.headers["x-tab-id"] : null;

    response.on("error", () => undefined);

    void (async () => {
      try {
        await sleep(shape.rttMs);
        const buildInfo = await getBuildInfo();
        response.setHeader("X-Request-Id", requestId);
        response.setHeader("X-Build-Id", String(buildInfo?.buildId ?? "unknown"));
        response.setHeader("Access-Control-Expose-Headers", "X-Request-Id, X-Build-Id");

        if (pathname === "/api/health") {
          bodyBytes = await sendJson(response, {
            ok: true,
            buildId: buildInfo?.buildId ?? null,
            sourceFingerprint: buildInfo?.sourceFingerprint ?? null,
            seed: 20261210,
            shape,
            serverTime: new Date().toISOString()
          });
          return;
        }

        if (pathname === "/api/build-info") {
          if (!buildInfo) {
            status = 503;
            bodyBytes = await sendJson(response, { ok: false, error: "build-info-missing" }, 503);
            return;
          }
          bodyBytes = await sendJson(response, buildInfo);
          return;
        }

        if (pathname === "/api/dock-status") {
          const batchId = requestUrl.searchParams.get("batchId") ?? "";
          const corePath = path.join(distRoot, "data", "batches.core.json");
          const core = JSON.parse(await readFile(corePath, "utf8")) as {
            seed: number;
            batches: Array<{
              batchId: string;
              dockRevision: string;
              dockStatus: DockZoneStatus[];
            }>;
          };
          const batch = core.batches.find((candidate) => candidate.batchId === batchId);
          if (!batch) {
            status = 404;
            bodyBytes = await sendJson(response, { ok: false, error: "batch-not-found", batchId }, 404);
            return;
          }
          bodyBytes = await sendJson(response, {
            ok: true,
            schema: "sorting-dock-refresh/v1",
            batchId: batch.batchId,
            dockRevision: batch.dockRevision,
            seed: core.seed,
            refreshedAt: new Date().toISOString(),
            dockStatus: batch.dockStatus
          });
          return;
        }

        let resolvedPath = path.resolve(distRoot, "." + pathname);
        if (resolvedPath !== distRoot && !resolvedPath.startsWith(distRoot + path.sep)) {
          status = 403;
          bodyBytes = await sendJson(response, { ok: false, error: "forbidden" }, 403);
          return;
        }

        let fileInfo: Awaited<ReturnType<typeof stat>>;
        try {
          fileInfo = await stat(resolvedPath);
        } catch {
          status = 404;
          bodyBytes = await sendJson(response, { ok: false, error: "not-found", path: pathname }, 404);
          return;
        }

        if (fileInfo.isDirectory()) resolvedPath = path.join(resolvedPath, "index.html");
        const buffer = await readFile(resolvedPath);
        const extension = path.extname(resolvedPath).toLowerCase();
        const contentType = MIME_TYPES[extension] ?? "application/octet-stream";
        const cacheControl =
          pathname === "/" || pathname === "/index.html"
            ? "no-cache"
            : pathname === "/build-info.json"
              ? "no-store"
              : pathname.startsWith("/assets/")
                ? "public, max-age=31536000, immutable"
                : pathname.startsWith("/data/")
                  ? "public, max-age=60"
                  : "no-cache";
        status = 200;
        bodyBytes = await sendBuffer(response, buffer, contentType, cacheControl);
      } catch (error) {
        status = 500;
        if (!response.headersSent) {
          bodyBytes = await sendJson(response, { ok: false, error: error instanceof Error ? error.message : String(error) }, 500).catch(() => 0);
        }
      } finally {
        if (!response.writableEnded) response.end();
        logs.push({
          requestId,
          startedAt: startedAtIso,
          durationMs: performance.now() - startedAt,
          method: request.method ?? "GET",
          url: request.url ?? "/",
          pathname,
          status,
          bodyBytes,
          kind,
          tabIdHeader,
          bandwidthMbps: shape.bandwidthMbps,
          rttMs: shape.rttMs
        });
      }
    })();
  });

  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(options.port ?? 0, "127.0.0.1", resolve);
  });

  const address = server.address() as AddressInfo;
  return {
    server,
    port: address.port,
    baseUrl: `http://127.0.0.1:${address.port}`,
    logs,
    setShape(nextShape: NetworkShape): void {
      shape = { ...nextShape };
      bucket.setBandwidth(shape.bandwidthMbps);
    },
    close: () =>
      new Promise<void>((resolve, reject) => {
        server.close((error) => (error ? reject(error) : resolve()));
      })
  };
}

