import { renderBodyElement } from '../cnote/render';
import type { FragmentRecord } from '../cnote/types';
import { h, yieldToEventLoop } from './dom';
import { categoryChips, formatDateTime, verdictBadge } from './components';
import { openFragmentDrawer } from './drawer';
import { getAdminDecision } from './prefs';
import type { AppState } from './state';

interface FilterState {
  query: string;
  decision: 'all' | 'publish' | 'return';
  category: string;
}

export function mountPublicView(root: HTMLElement, state: AppState): () => void {
  let cancelled = false;
  let renderToken = 0;
  const prefsKey = state.corpus.sourceName;
  const verdictById = new Map(state.report.verdicts.map((verdict) => [verdict.id, verdict]));
  const filter: FilterState = { query: '', decision: 'all', category: 'all' };

  const countPublish = state.report.publishCount;
  const countReturn = state.report.returnCount;

  const statRow = h('div', { class: 'stat-row', dataset: { testid: 'stat-row' } }, [
    h('div', { class: 'stat-chip total' }, [h('div', { class: 'num', dataset: { testid: 'total-count' } }, [String(state.report.total)]), h('div', { class: 'lbl' }, ['语料片段总数'])]),
    h('div', { class: 'stat-chip publish' }, [h('div', { class: 'num', dataset: { testid: 'publish-count' } }, [String(countPublish)]), h('div', { class: 'lbl' }, ['系统裁定可发布'])]),
    h('div', { class: 'stat-chip return' }, [h('div', { class: 'num', dataset: { testid: 'return-count' } }, [String(countReturn)]), h('div', { class: 'lbl' }, ['系统裁定需退回'])]),
  ]);

  const searchInput = h('input', {
    type: 'search',
    placeholder: '搜索编号 / 机构 / 标题 / 标签…',
    dataset: { testid: 'search-input' },
    oninput: (event: Event) => {
      filter.query = (event.target as HTMLInputElement).value.trim().toLowerCase();
      void renderList();
    },
  }) as HTMLInputElement;

  const tabs = h('div', { class: 'filter-tabs', role: 'tablist' }, [
    ['all', '全部'], ['publish', '可发布'], ['return', '需退回'],
  ].map(([value, label]) => h('button', {
    type: 'button',
    class: value === 'all' ? 'active' : '',
    dataset: { decisionFilter: value, testid: `filter-${value}` },
    onclick: () => {
      filter.decision = value as FilterState['decision'];
      tabs.querySelectorAll('button').forEach((button) => button.classList.toggle('active', button.dataset.decisionFilter === value));
      void renderList();
    },
  }, [label])));

  const categorySelect = h('select', {
    dataset: { testid: 'category-filter' },
    onchange: (event: Event) => {
      filter.category = (event.target as HTMLSelectElement).value;
      void renderList();
    },
  }, [
    h('option', { value: 'all' }, ['全部问题类别']),
    h('option', { value: 'node-completed' }, ['节点被补全']),
    h('option', { value: 'attribute-added' }, ['属性被添加']),
    h('option', { value: 'source-link-moved' }, ['来源链接位置改变']),
    h('option', { value: 'reference-bloat' }, ['引用层数体积膨胀']),
  ]) as HTMLSelectElement;

  const toolbar = h('div', { class: 'toolbar' }, [searchInput, tabs, categorySelect]);
  const list = h('div', { class: 'fragment-list', dataset: { testid: 'fragment-list' } });
  const status = h('div', { class: 'list-status', dataset: { testid: 'list-status' } }, ['正在载入注释正文…']);

  root.appendChild(h('div', { class: 'page-head' }, [
    h('h1', { class: 'page-title' }, ['公开展示页 · 注释片段逐条发布裁定']),
    h('p', { class: 'page-desc' }, [
      `当前语料 ${state.corpus.count} 条（${state.corpus.sourceName}，SHA-256 ${state.corpus.sha256.slice(0, 16)}…）。` +
      '列表使用同一 CNML 保真渲染器呈现完整正文；点击任意卡片打开备注区与可定位退回依据。',
    ]),
  ]));
  root.appendChild(statRow);
  root.appendChild(toolbar);
  root.appendChild(list);
  root.appendChild(status);

  function matches(fragment: FragmentRecord): boolean {
    const verdict = verdictById.get(fragment.id);
    if (!verdict) return false;
    const admin = getAdminDecision(prefsKey, fragment.id);
    const effective = admin ?? verdict.decision;
    if (filter.decision !== 'all' && effective !== filter.decision) return false;
    if (filter.category !== 'all' && !verdict.reasons.some((reason) => reason.category === filter.category)) return false;
    if (filter.query) {
      const haystack = [
        fragment.id, fragment.org, fragment.author, fragment.title, fragment.tags.join(' '),
        fragment.body, verdict.reasons.map((reason) => reason.message).join(' '),
      ].join(' ').toLowerCase();
      if (!haystack.includes(filter.query)) return false;
    }
    return true;
  }

  function buildCard(fragment: FragmentRecord): HTMLElement {
    const verdict = verdictById.get(fragment.id)!;
    const admin = getAdminDecision(prefsKey, fragment.id);
    const effective = admin ?? verdict.decision;
    return h('article', {
      class: `fragment-card verdict-${effective}`,
      dataset: { fragmentId: fragment.id, verdict: effective, testid: 'fragment-card' },
      onclick: (event: MouseEvent) => {
        if ((event.target as HTMLElement).closest('a,button,input,select,textarea')) return;
        openFragmentDrawer(state, fragment.id);
      },
    }, [
      h('div', { class: 'card-head' }, [
        h('span', { class: 'card-id' }, [fragment.id]),
        h('span', { class: 'card-title' }, [fragment.title]),
        h('span', { style: 'margin-left:auto' }, [verdictBadge(verdict, admin)]),
      ]),
      h('div', { class: 'card-meta' }, [
        h('span', {}, [fragment.org]),
        h('span', { class: 'dot' }),
        h('span', {}, [fragment.author]),
        h('span', { class: 'dot' }),
        h('span', {}, [formatDateTime(fragment.updatedAt)]),
      ]),
      h('div', { class: 'fragment-body', dataset: { testid: 'fragment-body' } }, [
        renderBodyElement(fragment, state.corpus),
      ]),
      h('div', { class: 'card-footer' }, [
        categoryChips(verdict),
        h('span', { class: 'spacer' }),
        effective === 'return'
          ? h('span', { class: 'card-evidence-hint', dataset: { testid: 'return-hint' } }, [`${verdict.reasons.length} 项可定位依据 · 点击查看`])
          : h('span', {}, ['保真核查通过 · 点击填写备注']),
      ]),
    ]);
  }

  async function renderList(): Promise<void> {
    const token = ++renderToken;
    const items = state.corpus.fragments.filter(matches);
    list.innerHTML = '';
    window.__LIST_READY__ = false;
    status.textContent = `匹配 ${items.length} 条，正在渲染完整正文…`;

    const FIRST_BATCH = 24;
    const CHUNK = 60;
    let index = 0;
    const first = items.slice(0, FIRST_BATCH);
    const firstFragment = document.createDocumentFragment();
    for (const fragment of first) firstFragment.appendChild(buildCard(fragment));
    list.appendChild(firstFragment);
    index = first.length;

    while (index < items.length) {
      await yieldToEventLoop();
      if (cancelled || token !== renderToken) return;
      const batch = items.slice(index, index + CHUNK);
      const fragment = document.createDocumentFragment();
      for (const item of batch) fragment.appendChild(buildCard(item));
      list.appendChild(fragment);
      index += batch.length;
      status.textContent = `已渲染 ${index} / ${items.length} 条完整正文`;
    }
    if (cancelled || token !== renderToken) return;
    window.__LIST_READY__ = true;
    status.textContent = `共 ${items.length} 条 · 全部正文已渲染（未使用占位或折叠）`;
  }

  void renderList();

  return () => {
    cancelled = true;
    renderToken += 1;
  };
}
