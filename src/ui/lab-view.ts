import { collectFidelity } from '../cnote/fidelity';
import { h } from './dom';
import { openFragmentDrawer } from './drawer';
import type { AppState } from './state';

export function mountLabView(root: HTMLElement, state: AppState): () => void {
  let running = false;
  const total = state.corpus.fragments.length;

  const bar = h('div', { class: 'lab-progress' }, [h('div', { class: 'lab-progress-bar', dataset: { testid: 'lab-bar' } })]);
  const status = h('p', { class: 'page-desc', dataset: { testid: 'lab-status' } }, ['尚未运行：点击按钮在真实 Chromium 中顺序采集全部片段的节点树序列化与可见文本。']);
  const grid = h('div', { class: 'lab-grid', dataset: { testid: 'lab-grid' } });
  const runButton = h('button', {
    class: 'btn primary',
    dataset: { testid: 'lab-run' },
    onclick: () => void run(),
  }, ['重新运行逐片段呈现采集']);

  root.appendChild(h('div', { class: 'page-head' }, [
    h('h1', { class: 'page-title' }, ['保真实验室 · 首次呈现节点树采集']),
    h('p', { class: 'page-desc' }, [
      '本页调用与公开展示完全相同的生产渲染器，对全集逐片段挂载、序列化真实 DOM 节点树并投影可见文本；' +
      '独立对照由验收脚本中的 Node oracle 逐片段比对，差异片段数必须为零。',
    ]),
  ]));
  root.appendChild(h('div', { class: 'toolbar' }, [runButton, status]));
  root.appendChild(bar);
  root.appendChild(grid);

  const cells = new Map<string, HTMLElement>();
  for (const fragment of state.corpus.fragments) {
    const cell = h('div', {
      class: 'lab-cell',
      dataset: { fragmentId: fragment.id, testid: 'lab-cell' },
      title: '点击查看该片段裁定详情',
      onclick: () => openFragmentDrawer(state, fragment.id),
    }, [h('span', {}, [fragment.id]), h('span', { class: 'mark' }, ['·'])]);
    cells.set(fragment.id, cell);
    grid.appendChild(cell);
  }

  async function run(): Promise<void> {
    if (running) return;
    running = true;
    runButton.disabled = true;
    const barFill = bar.firstElementChild as HTMLElement;
    status.textContent = '正在真实浏览器中逐片段采集…';
    try {
      await collectFidelity(state, (done, count, id) => {
        barFill.style.width = `${(done / count) * 100}%`;
        const cell = cells.get(id);
        if (cell) {
          cell.classList.add('ok');
          const mark = cell.querySelector('.mark');
          if (mark) mark.textContent = '✓';
        }
        if (done % 50 === 0 || done === count) status.textContent = `已采集 ${done} / ${count}（${id}）`;
      });
      status.textContent = `采集完成：${total} 个片段均已在真实 DOM 中呈现；请运行 npm run accept 由独立 oracle 逐片段比对。`;
    } catch (error) {
      status.textContent = `采集异常：${String(error)}`;
    } finally {
      running = false;
      runButton.disabled = false;
    }
  }

  // 进入实验室后自动采集一次，便于人工在浏览器中直接观察。
  requestAnimationFrame(() => void run());
  return () => undefined;
}
