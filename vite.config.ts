import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig, type Plugin } from 'vite';
import type { BuildMeta } from './src/cnote/types';

const configDir = dirname(fileURLToPath(import.meta.url));
const buildMetaPath = resolve(configDir, 'src/generated/build-meta.json');
const buildMeta = JSON.parse(readFileSync(buildMetaPath, 'utf8')) as BuildMeta;

// 把构建标识作为静态产物 build-meta.json 一并发布，供浏览器与验收脚本核对同一构建。
function emitBuildMetaPlugin(meta: BuildMeta): Plugin {
  return {
    name: 'cnote-emit-build-meta',
    generateBundle() {
      this.emitFile({
        type: 'asset',
        fileName: 'build-meta.json',
        source: `${JSON.stringify(meta, null, 2)}\n`,
      });
    },
  };
}

export default defineConfig({
  base: './',
  // corpus/ 下的两份 JSON 作为同源静态数据原样发布到 dist 根目录。
  publicDir: 'corpus',
  plugins: [emitBuildMetaPlugin(buildMeta)],
  define: {
    __BUILD_META__: JSON.stringify(buildMeta),
  },
  build: {
    target: 'es2020',
    sourcemap: false,
    cssCodeSplit: false,
    minify: 'esbuild',
    reportCompressedSize: false,
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      output: {
        entryFileNames: 'assets/app-[hash].js',
        assetFileNames: 'assets/[name]-[hash][extname]',
      },
    },
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
  },
});
