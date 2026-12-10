import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => {
  const exportCondition = process.env.VITE_EXPORT || mode;
  const dataScale = Number(process.env.VITE_DATA_SCALE || '1');
  const buildId = process.env.BUILD_ID || `TRAIL-${exportCondition.toUpperCase()}-S${dataScale}-local`;
  const sourceFingerprint = process.env.SOURCE_FINGERPRINT || 'local-source';

  return {
    base: './',
    plugins: [react()],
    define: {
      __EXPORT_CONDITION__: JSON.stringify(exportCondition),
      __DATA_SCALE__: JSON.stringify(dataScale),
      __BUILD_ID__: JSON.stringify(buildId),
      __SOURCE_FINGERPRINT__: JSON.stringify(sourceFingerprint),
    },
    build: {
      target: 'es2020',
      sourcemap: false,
      cssCodeSplit: true,
      reportCompressedSize: false,
      chunkSizeWarningLimit: 1200,
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (id.includes('node_modules/react') || id.includes('node_modules/react-dom') || id.includes('node_modules/scheduler')) {
              return 'react-runtime';
            }
            return undefined;
          },
        },
      },
    },
  };
});
