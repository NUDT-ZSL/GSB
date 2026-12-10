// 面板注册表：每块面板独立动态分块，首屏只预取初始面板，其余按需加载。
import { panelList } from './generated/materials';

export type PanelModule = {
  render: (container: HTMLElement) => void;
};

export type PanelMeta = (typeof panelList.panels)[number];

const loaders: Record<string, () => Promise<PanelModule>> = {
  'scope-1': () => import('./panels/scope-1'),
  'scope-2': () => import('./panels/scope-2'),
  'scope-3': () => import('./panels/scope-3'),
  'spectrum-1': () => import('./panels/spectrum-1'),
  'spectrum-2': () => import('./panels/spectrum-2'),
  'spectrum-3': () => import('./panels/spectrum-3'),
  'thermal-1': () => import('./panels/thermal-1'),
  'thermal-2': () => import('./panels/thermal-2'),
  'thermal-3': () => import('./panels/thermal-3'),
  'stage-1': () => import('./panels/stage-1'),
  'stage-2': () => import('./panels/stage-2'),
  'stage-3': () => import('./panels/stage-3'),
};

export function panelsForScale(scale: 'baseline' | 'scale3'): PanelMeta[] {
  const all = [...panelList.panels].sort((a, b) => a.orderIndex - b.orderIndex);
  return scale === 'baseline' ? all.filter((panel) => panel.baseline) : all;
}

export function loadPanel(id: string): Promise<PanelModule> {
  const loader = loaders[id];
  if (!loader) return Promise.reject(new Error(`no loader for panel ${id}`));
  return loader();
}
