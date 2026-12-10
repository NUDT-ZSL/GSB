import { defineConfig } from 'vite';
import { resolve } from 'node:path';

// 多面板控制台：应用外壳 + 独立 worker + 按面板分块，仅首画面板进入首屏包。
export default defineConfig({
  base: './',
  define: {
    'window.__BUILD_ID__': JSON.stringify(process.env.BUILD_ID ?? '__BUILD_ID_PLACEHOLDER__'),
    'window.__GIT_HEAD__': JSON.stringify(process.env.GIT_HEAD ?? '__GIT_HEAD_PLACEHOLDER__'),
  },
  build: {
    target: 'es2022',
    outDir: 'dist',
    assetsDir: 'assets',
    cssCodeSplit: false,
    modulePreload: { polyfill: false },
    minify: 'esbuild',
    sourcemap: false,
    manifest: true,
    rollupOptions: {
      input: {
        main: resolve(__dirname, 'index.html'),
      },
      output: {
        manualChunks: undefined,
        entryFileNames: 'assets/[name]-[hash].js',
        chunkFileNames: 'assets/[name]-[hash].js',
        assetFileNames: 'assets/[name]-[hash][extname]',
      },
    },
  },
  worker: {
    format: 'es',
    rollupOptions: {
      output: {
        entryFileNames: 'assets/worker-[hash].js',
      },
    },
  },
});
