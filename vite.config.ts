import { resolve } from "node:path";
import { existsSync, readFileSync } from "node:fs";
import { defineConfig } from "vite";

const releaseRoot = resolve(process.cwd(), "work/release-src");
const inputsPath = resolve(releaseRoot, ".vite-inputs.json");
const pageFiles: string[] = existsSync(inputsPath)
  ? ((JSON.parse(readFileSync(inputsPath, "utf8")) as { pageFiles: string[] })
      .pageFiles ?? [])
  : [];

export default defineConfig({
  root: releaseRoot,
  appType: "mpa",
  publicDir: false,
  base: "/",
  build: {
    outDir: resolve(process.cwd(), "dist"),
    emptyOutDir: true,
    sourcemap: false,
    minify: false,
    cssMinify: false,
    modulePreload: false,
    reportCompressedSize: false,
    assetsInlineLimit: 4096,
    rollupOptions: {
      input: {
        index: resolve(releaseRoot, "index.html"),
        ...Object.fromEntries(
          pageFiles.map((pageFile, index) => [
            `shared-${index}`,
            resolve(releaseRoot, pageFile),
          ]),
        ),
      },
    },
  },
  preview: {
    host: "127.0.0.1",
    port: 4173,
    strictPort: true,
    headers: {
      "Content-Security-Policy":
        "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
      "Cache-Control": "no-store",
    },
  },
});
