import { mountWorkbook } from './app.js';

const root = document.getElementById('app');
if (!root) throw new Error('缺少 #app 挂载节点');

mountWorkbook(root).catch((error: unknown) => {
  const message = error instanceof Error ? error.message : String(error);
  const box = document.createElement('div');
  box.className = 'error-state app-fatal-error';
  box.textContent = `工作台启动失败：${message}`;
  root.appendChild(box);
  throw error;
});
