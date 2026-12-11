import './styles/base.css';
import './styles/view.css';
import { renderFragments } from './renderer';
import type { ViewId } from '../engine/types';
import { mountInspectionPanel } from './inspect';
import { exposeAttributionTimer } from './attribution-timing';
import { loadPipelineData } from './data-loader';

declare global {
  interface Window {
    __WB_ATTRIBUTION_READY__?: boolean;
  }
}

export async function bootstrapView(view: ViewId): Promise<void> {
  const host = document.querySelector<HTMLElement>('[data-wb-host]');
  if (host === null) {
    return;
  }
  const pipelineOutput = await loadPipelineData();
  renderFragments(pipelineOutput.fragments, host, view, pipelineOutput.elementValues);
  mountInspectionPanel(pipelineOutput, view);
  exposeAttributionTimer(pipelineOutput.fragments);

  // 标记正文可见文字已可读，供性能观测读取（首屏可读时刻口径）。
  requestAnimationFrame(() => {
    document.documentElement.setAttribute('data-wb-readable', 'true');
  });
}
