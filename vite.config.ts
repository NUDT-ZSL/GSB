import { defineConfig } from 'vite';
import { resolve } from 'node:path';

// 交付侧收敛配置：
// - 不生成任何 sourcemap / manifest，产物中不存在 sourceMappingURL 与 sources 映射；
// - 入口、分块与资源文件名一律使用内容哈希泛化命名，不出现页面/模块语义名；
// - 压缩移除注释与调试信息，业务数据经运行时配置接口加载，不把资料路径打进模块。
export default defineConfig({
  root: resolve(__dirname),
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    sourcemap: false,
    manifest: false,
    minify: 'esbuild',
    target: 'es2020',
    cssCodeSplit: true,
    reportCompressedSize: false,
    chunkSizeWarningLimit: 200,
    rollupOptions: {
      input: {
        rules: resolve(__dirname, 'index.html'),
        devices: resolve(__dirname, 'devices.html'),
      },
      output: {
        entryFileNames: 'assets/[hash].js',
        chunkFileNames: 'assets/[hash].js',
        assetFileNames: 'assets/[hash][extname]',
      },
    },
  },
  esbuild: {
    legalComments: 'none',
  },
});
