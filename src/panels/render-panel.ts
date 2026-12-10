// 面板 DOM 渲染助手：固定 2×2 读数网格，骨架与取值共用同一布局，杜绝文本替换位移。
import { deviceConfig } from '../generated/materials';

export type RenderedReadout = { key: string; element: HTMLElement; valueElement: HTMLElement };

export function renderPanelSkeleton(panelId: string, container: HTMLElement): RenderedReadout[] {
  const panel = deviceConfig.panels.find((candidate) => candidate.id === panelId);
  if (!panel) throw new Error(`unknown panel ${panelId}`);
  container.innerHTML = '';
  const grid = document.createElement('section');
  grid.className = 'readout-grid';
  grid.setAttribute('aria-label', `${panel.name}读数区`);
  const rendered: RenderedReadout[] = [];
  for (const readout of panel.readouts) {
    const block = document.createElement('article');
    block.className = 'readout-block';
    block.dataset.key = readout.key;

    const label = document.createElement('span');
    label.className = 'readout-label';
    label.textContent = readout.label;

    const value = document.createElement('span');
    value.className = 'readout-value';
    // 固定占位字符保证取值前后读数块几何完全一致（不依赖空文本收缩）。
    value.textContent = '—';
    value.dataset.key = readout.key;

    block.append(label, value);
    grid.append(block);
    rendered.push({ key: readout.key, element: block, valueElement: value });
  }
  container.append(grid);
  return rendered;
}
