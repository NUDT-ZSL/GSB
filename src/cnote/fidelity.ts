import { sampleFragmentPresentation, type FidelitySample } from './render';
import { yieldToEventLoop } from '../ui/dom';
import type { AppState } from '../ui/state';

// 顺序挂载-采集-移除全部片段，保持内存平稳；每个片段都经过生产渲染器首次呈现。
export async function collectFidelity(
  state: AppState,
  onProgress?: (done: number, total: number, id: string) => void,
): Promise<FidelitySample[]> {
  const host = document.createElement('div');
  host.dataset.testid = 'fidelity-probe-host';
  host.style.cssText = 'position:fixed;left:-10000px;top:0;width:1000px;';
  document.body.appendChild(host);
  const samples: FidelitySample[] = [];
  const fragments = state.corpus.fragments;
  try {
    for (let index = 0; index < fragments.length; index += 1) {
      const fragment = fragments[index];
      samples.push(sampleFragmentPresentation(fragment, state.corpus, host));
      onProgress?.(index + 1, fragments.length, fragment.id);
      if (index % 40 === 39) await yieldToEventLoop();
    }
  } finally {
    host.remove();
  }
  return samples;
}
