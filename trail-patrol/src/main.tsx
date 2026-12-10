import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import { installPerformanceHooks } from './lib/metrics';
import './styles.css';

installPerformanceHooks();

window.__TRAIL_STATE__ = {
  ready: false,
  readyAtMs: null,
  buildId: __BUILD_ID__,
  exportCondition: __EXPORT_CONDITION__,
  dataScale: __DATA_SCALE__,
  renderedPoints: 0,
  renderedAnnotations: 0,
  view: null,
  panel: null,
  online: navigator.onLine,
};

const rootElement = document.getElementById('root');
if (!rootElement) throw new Error('缺少 #root 挂载节点');

createRoot(rootElement).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    window.setTimeout(() => {
      navigator.serviceWorker.register(`${import.meta.env.BASE_URL}sw.js`).catch((error) => {
        console.warn('Service worker registration failed', error);
      });
    }, 800);
  });
}
