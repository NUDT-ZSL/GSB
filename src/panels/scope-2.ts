// 面板分块：示波通道 B（scope-2），由 scripts/build-panel-modules.mjs 生成。
import { renderPanelSkeleton } from './render-panel';

export function render(container: HTMLElement): void {
  renderPanelSkeleton("scope-2", container);
}
