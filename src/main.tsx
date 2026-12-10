import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import { workbench } from './store';
import './styles.css';

const container = document.getElementById('root');
if (!container) throw new Error('缺少 #root 挂载节点');

createRoot(container).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);

(window as unknown as { __GSB_WORKBENCH__: typeof workbench }).__GSB_WORKBENCH__ = workbench;
