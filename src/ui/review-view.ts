import { CATEGORY_META } from '../cnote/audit';
import type { FragmentRecord } from '../cnote/types';
import { h } from './dom';
import { categoryChips, verdictBadge } from './components';
import { openFragmentDrawer } from './drawer';
import { getAdminDecision } from './prefs';
import type { AppState } from './state';

export function mountReviewView(root: HTMLElement, state: AppState, initialId?: string): () => void {
  const prefsKey = state.corpus.sourceName;
  let decisionFilter: 'all' | 'publish' | 'return' = 'all';
  let categoryFilter = 'all';
  let query = '';

  root.appendChild(h('div', { class: 'page-head' }, [
    h('h1', { class: 'page-title' }, ['裁定工作台 · 逐片段结论与退回依据']),
    h('p', { class: 'page-desc' }, [
      '每条片段都有确定的系统裁定与核查链；需退回条目标明问题类别与片段内位置，协作者可只修改该条。',
    ]),
  ]));

  const resultCount = h('span', { class: 'check-detail', dataset: { testid: 'review-count' } }, ['']);
  const searchInput = h('input', {
    type: 'search', placeholder: '搜索编号 / 标题 / 机构…', dataset: { testid: 'review-search' },
    oninput: (event: Event) => { query = (event.target as HTMLInputElement).value.trim().toLowerCase(); renderRows(); },
  }) as HTMLInputElement;

  const tabs = h('div', { class: 'filter-tabs' }, [
    ['all', `全部 ${state.report.total}`],
    ['publish', `可发布 ${state.report.publishCount}`],
    ['return', `需退回 ${state.report.returnCount}`],
  ].map(([value, label]) => h('button', {
    type: 'button', class: value === 'all' ? 'active' : '',
    dataset: { reviewFilter: value, testid: `review-tab-${value}` },
    onclick: () => {
      decisionFilter = value as typeof decisionFilter;
      tabs.querySelectorAll('button').forEach((button) => button.classList.toggle('active', button.dataset.reviewFilter === value));
      renderRows();
    },
  }, [label])));

  const categorySelect = h('select', {
    dataset: { testid: 'review-category' },
    onchange: (event: Event) => { categoryFilter = (event.target as HTMLSelectElement).value; renderRows(); },
  }, [
    h('option', { value: 'all' }, ['全部问题类别']),
    ...Object.entries(CATEGORY_META).map(([value, meta]) => h('option', { value }, [meta.short])),
  ]) as HTMLSelectElement;

  root.appendChild(h('div', { class: 'toolbar' }, [searchInput, tabs, categorySelect, resultCount]));
  root.appendChild(h('div', { class: 'review-head' }, [
    h('span', {}, ['编号']), h('span', {}, ['片段 / 机构']), h('span', {}, ['裁定']),
    h('span', {}, ['问题类别']), h('span', { style: 'text-align:right' }, ['依据']),
  ]));
  const grid = h('div', { class: 'review-grid', dataset: { testid: 'review-grid' } });
  root.appendChild(grid);

  function matches(fragment: FragmentRecord): boolean {
    const verdict = state.report.verdicts.find((item) => item.id === fragment.id)!;
    const admin = getAdminDecision(prefsKey, fragment.id);
    const effective = admin ?? verdict.decision;
    if (decisionFilter !== 'all' && effective !== decisionFilter) return false;
    if (categoryFilter !== 'all' && !verdict.reasons.some((reason) => reason.category === categoryFilter)) return false;
    if (query) {
      const haystack = [fragment.id, fragment.title, fragment.org, fragment.author, fragment.tags.join(' ')].join(' ').toLowerCase();
      if (!haystack.includes(query)) return false;
    }
    return true;
  }

  function renderRows(): void {
    const items = state.corpus.fragments.filter(matches);
    resultCount.textContent = `显示 ${items.length} / ${state.report.total} 条`;
    grid.innerHTML = '';
    const fragment = document.createDocumentFragment();
    for (const item of items) {
      const verdict = state.report.verdicts.find((v) => v.id === item.id)!;
      const admin = getAdminDecision(prefsKey, item.id);
      const row = h('div', {
        class: 'review-row',
        role: 'button',
        tabindex: '0',
        dataset: { fragmentId: item.id, verdict: admin ?? verdict.decision, testid: 'review-row' },
        onclick: () => openFragmentDrawer(state, item.id),
        onkeydown: (event: KeyboardEvent) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            openFragmentDrawer(state, item.id);
          }
        },
      }, [
        h('span', { class: 'r-id' }, [item.id]),
        h('div', { style: 'min-width:0' }, [
          h('div', { class: 'r-title' }, [item.title]),
          h('div', { class: 'r-org' }, [`${item.org} · ${item.author}`]),
        ]),
        h('span', {}, [verdictBadge(verdict, admin)]),
        h('span', { class: 'r-cats' }, [categoryChips(verdict)]),
        h('span', { class: 'r-go' }, [
          verdict.decision === 'return' ? `${verdict.reasons.length} 条定位依据 →` : '查看核查链 →',
        ]),
      ]);
      fragment.appendChild(row);
    }
    grid.appendChild(fragment);
  }

  renderRows();

  if (initialId) {
    const exists = state.corpus.fragmentsById.has(initialId);
    if (exists) {
      requestAnimationFrame(() => openFragmentDrawer(state, initialId));
    }
  }

  return () => undefined;
}
