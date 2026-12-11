import { mountDesk } from './app.js';

const root = document.getElementById('app');
if (!root) throw new Error('缺少 #app 挂载节点');

mountDesk(root).catch((error: unknown) => {
  const message = error instanceof Error ? error.message : String(error);
  const box = document.createElement('div');
  box.className = 'app-fatal-error';
  box.textContent = `成果图版说明台启动失败：${message}`;
  root.appendChild(box);
  throw error;
});
