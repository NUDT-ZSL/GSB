import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import { installDebugApi } from './debug-api';
import './styles.css';

installDebugApi();

const container = document.getElementById('root');
if (!container) throw new Error('缺少 #root 挂载点');

createRoot(container).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
