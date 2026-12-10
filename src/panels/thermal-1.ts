// 面板分块：温控 A（thermal-1），由 scripts/build-panel-modules.mjs 生成。
import { renderPanelSkeleton } from './render-panel';

export function render(container: HTMLElement): void {
  renderPanelSkeleton("thermal-1", container);
}
