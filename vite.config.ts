import { defineConfig } from "vite";

// 零运行时第三方依赖：产物只有自有 TS/CSS。
// cssCodeSplit=false => 全部样式合并进单个首屏 CSS，次级路由切换不产生 CSS 请求。
export default defineConfig({
  base: "/",
  build: {
    target: "es2020",
    cssCodeSplit: false,
    sourcemap: false,
    minify: "esbuild",
    assetsInlineLimit: 4096,
    rollupOptions: {
      output: {
        chunkFileNames: "assets/[name]-[hash].js",
        entryFileNames: "assets/[name]-[hash].js",
        assetFileNames: "assets/[name]-[hash][extname]",
      },
    },
  },
  server: {
    port: 4319,
    strictPort: false,
  },
  preview: {
    port: 4319,
    strictPort: false,
  },
});
