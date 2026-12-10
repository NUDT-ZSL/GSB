import { defineConfig } from "vite";

export default defineConfig({
  base: "/",
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    target: "es2020",
    assetsInlineLimit: 0,
    manifest: true,
  },
  server: {
    host: "127.0.0.1",
    port: 43165,
    strictPort: true,
  },
  preview: {
    host: "127.0.0.1",
    port: 43165,
    strictPort: true,
  },
});
