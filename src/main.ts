import './styles.css';
import { mountDesk } from './app.js';

const root = document.querySelector<HTMLElement>('#app');
if (!root) throw new Error('缺少 #app 挂载点');

void mountDesk(root).catch((error: unknown) => {
  const message = error instanceof Error ? error.message : String(error);
  root.innerHTML = `<div class="fatal-error"><h1>工作台启动失败</h1><p></p></div>`;
  const paragraph = root.querySelector('p');
  if (paragraph) paragraph.textContent = message;
  console.error(error);
});
