import { defineConfig } from "vite";

export default defineConfig({
  build: {
    sourcemap: false,
    assetsDir: "assets",
    rollupOptions: {
      output: {
        assetFileNames: (assetInfo) =>
          assetInfo.name?.endsWith(".css")
            ? "assets/site.css"
            : "assets/[name][extname]",
      },
    },
  },
});
