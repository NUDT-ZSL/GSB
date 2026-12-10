import { defineConfig } from "vite";

const profile = process.env.BUILD_PROFILE === "legacy" ? "legacy" : "current";
const outDir = process.env.VITE_OUT_DIR || "dist";

export default defineConfig({
  base: "/",
  define: {
    __PROFILE__: JSON.stringify(profile),
  },
  build: {
    outDir,
    emptyOutDir: true,
    sourcemap: false,
    target: "es2022",
  },
});
