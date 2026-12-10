// 面板分块：样品台 A（stage-1），由 scripts/build-panel-modules.mjs 生成。
import { renderPanelSkeleton } from './render-panel';

export function render(container: HTMLElement): void {
  renderPanelSkeleton("stage-1", container);
}
