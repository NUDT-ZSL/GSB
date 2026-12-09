import { resolve } from "node:path";
import { defineConfig } from "vite";

export default defineConfig({
  root: resolve(process.cwd()),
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
    reportCompressedSize: false
  },
  preview: {
    host: "127.0.0.1",
    port: 4173,
    strictPort: true,
    headers: {
      "Content-Security-Policy":
        "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'none'; script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
      "Cache-Control": "no-store"
    }
  }
});
