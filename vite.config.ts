import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { resolve } from 'node:path';

const profile = process.env.VITE_PROFILE === 'scale' ? 'scale' : 'standard';
const buildId = process.env.GSB_BUILD_ID || `local-${profile}`;

export default defineConfig({
  base: './',
  plugins: [react()],
  resolve: {
    alias: {
      '@corpus': resolve(__dirname, `src/data/corpus.${profile}.generated.ts`),
    },
  },
  define: {
    __GSB_PROFILE__: JSON.stringify(profile),
    __GSB_BUILD_ID__: JSON.stringify(buildId),
  },
  build: {
    outDir: `dist-${profile}`,
    emptyOutDir: true,
    target: 'es2020',
    cssCodeSplit: false,
    sourcemap: false,
    reportCompressedSize: false,
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
  },
});
