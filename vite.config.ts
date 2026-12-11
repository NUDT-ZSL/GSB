import { defineConfig } from "vite";

export default defineConfig({
  base: "/",
  build: {
    target: "es2022",
    cssCodeSplit: false,
    reportCompressedSize: true,
    assetsInlineLimit: 4096
  },
  server: {
    host: "127.0.0.1",
    port: 4173
  }
});
