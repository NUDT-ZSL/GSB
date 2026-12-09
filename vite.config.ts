import { defineConfig } from "vite";
import { resolve } from "node:path";

export default defineConfig({
  root: resolve(process.cwd(), "src/web"),
  build: {
    outDir: resolve(process.cwd(), "dist/app"),
    emptyOutDir: true,
    sourcemap: false,
    target: "es2022",
  },
  base: "/",
});
