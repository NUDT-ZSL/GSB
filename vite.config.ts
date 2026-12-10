import { defineConfig } from "vite";

export default defineConfig({
  base: "/",
  build: {
    target: "es2020",
    sourcemap: false,
    cssCodeSplit: false,
    reportCompressedSize: false,
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      output: {
        entryFileNames: "assets/index.js",
        chunkFileNames: "assets/chunk-[name].js",
        assetFileNames: "assets/[name][extname]"
      }
    }
  },
  server: {
    host: "127.0.0.1",
    port: 4188,
    strictPort: false
  },
  preview: {
    host: "127.0.0.1",
    port: 4188
  }
});
