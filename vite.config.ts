import { resolve } from "node:path";
import { defineConfig } from "vite";

export default defineConfig({
  appType: "mpa",
  build: {
    manifest: true,
    rollupOptions: {
      input: {
        main: resolve(__dirname, "index.html"),
        audit: resolve(__dirname, "audit.html"),
        lab: resolve(__dirname, "internal/lab.html")
      }
    }
  }
});
