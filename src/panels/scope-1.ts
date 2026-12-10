// 面板分块：示波通道 A（scope-1），由 scripts/build-panel-modules.mjs 生成。
import { renderPanelSkeleton } from './render-panel';

export function render(container: HTMLElement): void {
  renderPanelSkeleton("scope-1", container);
}
