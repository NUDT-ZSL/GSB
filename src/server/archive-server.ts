import express, { type Express, type Request, type Response } from "express";
import { createServer, type Server } from "node:http";
import { resolve } from "node:path";
import { readJson, ROOT } from "../util.js";
import type { CorpusFile } from "../core/corpus.js";
import { renderCatalogSheet } from "./render-pages.js";

export const SECURITY_HEADERS: Record<string, string> = {
  "Content-Security-Policy":
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "Cache-Control": "no-store",
  "X-Frame-Options": "DENY",
};

export interface ArchiveServer {
  app: Express;
  server: Server;
  baseUrl: string;
  port: number;
  close: () => Promise<void>;
}

export async function startArchiveServer(options?: {
  distDir?: string;
  port?: number;
}): Promise<ArchiveServer> {
  const distDir = resolve(ROOT, options?.distDir ?? "dist/app");
  const corpus = readJson<CorpusFile>(resolve(ROOT, "data/corpus.json"));
  const app = express();
  app.disable("x-powered-by");

  app.use((_request: Request, response: Response, next) => {
    for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
      response.setHeader(name, value);
    }
    next();
  });

  app.get("/health", (_request: Request, response: Response) => {
    response.status(200).json({ ok: true, service: "historical-map-archive-audit" });
  });

  app.get("/catalog/sheets/:sheetId", (request: Request, response: Response) => {
    const sheetId = request.params.sheetId ?? "";
    const fragment = corpus.fragments.find((item) => item.sheetNo === sheetId);
    response
      .status(200)
      .setHeader("Content-Type", "text/html; charset=utf-8")
      .send(renderCatalogSheet(sheetId, fragment));
  });

  app.use(
    express.static(distDir, {
      extensions: ["html"],
      index: "index.html",
      fallthrough: true,
      setHeaders: (response) => {
        for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
          response.setHeader(name, value);
        }
      },
    }),
  );

  app.get("*", (_request: Request, response: Response) => {
    response.status(404).type("text/plain; charset=utf-8").send("not found");
  });

  const server = createServer(app);
  await new Promise<void>((resolveListen, rejectListen) => {
    server.once("error", rejectListen);
    server.listen(options?.port ?? 0, "127.0.0.1", () => resolveListen());
  });

  const address = server.address();
  if (!address || typeof address === "string") {
    throw new Error("Express server did not bind to a TCP port");
  }
  const port = address.port;
  return {
    app,
    server,
    port,
    baseUrl: `http://127.0.0.1:${port}`,
    close: () =>
      new Promise<void>((resolveClose, rejectClose) => {
        server.close((error) => (error ? rejectClose(error) : resolveClose()));
      }),
  };
}
