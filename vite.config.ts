import { defineConfig } from 'vite';

export default defineConfig({
  base: './',
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    target: 'es2020',
    cssCodeSplit: false,
    sourcemap: false,
    minify: 'esbuild',
    reportCompressedSize: false,
  },
  server: {
    host: '127.0.0.1',
    port: 43210,
  },
});
