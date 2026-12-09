import type { RuleBatchFile, RuleItem } from '../shared/types';
import { getConsoleState, instrumentHandler, markReady, nextAnimationFrame } from '../shared/perf';
import { clearNode, el, openModal, showToast } from '../shared/dom';
import {
  applyBatchToNav,
  fetchBatchFile,
  renderBatchBadge,
  renderError,
  resolveBatch,
} from '../shared/shell';

const batch = resolveBatch();
getConsoleState('rules', batch);
applyBatchToNav(batch);
renderBatchBadge(batch);

const listEl = document.getElementById('rule-list') as HTMLElement;
const chipsEl = document.getElementById('category-chips') as HTMLElement;
const searchEl = document.getElementById('rule-search') as HTMLInputElement;
const metaEl = document.getElementById('rule-count-meta') as HTMLElement;

let rules: RuleItem[] = [];
let activeCategory = 'all';
let query = '';
let selectedId: string | null = null;

interface CategoryFacet {
  key: string;
  label: string;
  count: number;
}

function buildFacets(items: RuleItem[]): CategoryFacet[] {
  const order: CategoryFacet[] = [];
  const index = new Map<string, CategoryFacet>();
  for (const rule of items) {
    let facet = index.get(rule.categoryKey);
    if (!facet) {
      facet = { key: rule.categoryKey, label: rule.categoryLabel, count: 0 };
      index.set(rule.categoryKey, facet);
      order.push(facet);
    }
    facet.count += 1;
  }
  return order;
}

function matchesQuery(rule: RuleItem, keyword: string): boolean {
  if (!keyword) return true;
  const haystack = `${rule.code} ${rule.itemName} ${rule.categoryLabel} ${rule.unit} ${rule.rangeText}`.toLowerCase();
  return haystack.includes(keyword);
}

function visibleRules(): RuleItem[] {
  return rules.filter((rule) =>
    (activeCategory === 'all' || rule.categoryKey === activeCategory) && matchesQuery(rule, query),
  );
}

function updateChipPressed(): void {
  chipsEl.querySelectorAll<HTMLButtonElement>('.chip').forEach((chip) => {
    chip.setAttribute('aria-pressed', String(chip.dataset.category === activeCategory));
  });
}

function renderChips(facets: CategoryFacet[]): void {
  clearNode(chipsEl);
  const allChip = el('button', {
    className: 'chip',
    text: `全部 ${rules.length}`,
    attrs: { type: 'button' },
    dataset: { category: 'all' },
    aria: { pressed: 'true' },
    on: {
      click: instrumentHandler('rule-category-chip', () => {
        activeCategory = 'all';
        updateChipPressed();
        renderList();
      }),
    },
  });
  chipsEl.append(allChip);
  for (const facet of facets) {
    const chip = el('button', {
      className: 'chip',
      text: `${facet.label} ${facet.count}`,
      attrs: { type: 'button' },
      dataset: { category: facet.key },
      aria: { pressed: 'false' },
      on: {
        click: instrumentHandler('rule-category-chip', () => {
          activeCategory = facet.key;
          updateChipPressed();
          renderList();
        }),
      },
    });
    chipsEl.append(chip);
  }
}

function openRuleDetail(rule: RuleItem): void {
  selectedId = rule.id;
  listEl.querySelectorAll<HTMLElement>('.row').forEach((row) => {
    row.setAttribute('aria-selected', String(row.dataset.ruleId === rule.id));
  });

  const modal = el('div', { className: 'modal' });
  const head = el('div', { className: 'modal-head' },
    el('div', {},
      el('h2', { className: 'modal-title', text: rule.itemName }),
      el('div', { className: 'modal-code', text: `${rule.code} · ${rule.categoryLabel}` }),
    ),
    el('button', {
      className: 'modal-close',
      text: '×',
      attrs: { type: 'button', 'data-modal-close': 'true', 'aria-label': '关闭详情' },
      on: { click: instrumentHandler('rule-modal-close', () => close()) },
    }),
  );
  modal.append(head);

  const grid = el('dl', { className: 'detail-grid' });
  grid.append(
    el('dt', { text: '单位' }), el('dd', { text: rule.unit, dataset: { field: 'unit' } }),
    el('dt', { text: '标准范围' }), el('dd', { text: rule.rangeText, dataset: { field: 'rangeText' } }),
    el('dt', { text: '点检方法' }), el('dd', { text: rule.method, dataset: { field: 'method' } }),
    el('dt', { text: '巡检周期' }), el('dd', { text: rule.cycle, dataset: { field: 'cycle' } }),
  );
  modal.append(grid);
  modal.append(el('p', { className: 'modal-note', text: rule.detail }));

  const actions = el('div', { className: 'modal-actions' },
    el('a', {
      className: 'btn',
      text: rule.helpLabel,
      attrs: { href: rule.helpUrl, target: '_blank', rel: 'noopener noreferrer' },
    }),
    el('button', {
      className: 'btn secondary',
      text: '关闭',
      attrs: { type: 'button' },
      on: { click: instrumentHandler('rule-modal-close', () => close()) },
    }),
  );
  modal.append(actions);

  const close = openModal(modal);
  showToast(`已选择规则 ${rule.code}`);
}

function renderList(): void {
  const items = visibleRules();
  clearNode(listEl);

  if (items.length === 0) {
    listEl.append(el('div', {
      className: 'empty-state',
      text: `没有匹配“${query}”的规则条目，请调整搜索或类别筛选。`,
    }));
  } else {
    for (const rule of items) {
      const helpLink = el('a', {
        className: 'help-link',
        text: rule.helpLabel,
        dataset: { field: 'helpLabel' },
        attrs: { href: rule.helpUrl, target: '_blank', rel: 'noopener noreferrer' },
        on: { click: (event) => event.stopPropagation() },
      });
      const row = el('div', {
        className: 'row rule-row',
        attrs: {
          role: 'listitem',
          tabindex: '0',
          'aria-selected': String(selectedId === rule.id),
          'aria-label': `${rule.code} ${rule.itemName}`,
        },
        dataset: { ruleId: rule.id },
        on: {
          click: instrumentHandler('rule-row-click', () => openRuleDetail(rule)),
          keydown: instrumentHandler('rule-row-keydown', (event: Event) => {
            const keyEvent = event as KeyboardEvent;
            if (keyEvent.key === 'Enter' || keyEvent.key === ' ') {
              event.preventDefault();
              openRuleDetail(rule);
            }
          }),
        },
      },
        el('span', { className: 'cell-code', dataset: { field: 'code' }, text: rule.code }),
        el('span', { className: 'cell-name', dataset: { field: 'itemName' }, text: rule.itemName }),
        el('span', { className: 'cell-unit', dataset: { field: 'unit' }, text: rule.unit }),
        el('span', { className: 'cell-range', dataset: { field: 'rangeText' }, text: rule.rangeText }),
        el('span', {
          className: 'cell-method',
          dataset: { field: 'methodCycle' },
          text: `${rule.method} · ${rule.cycle}`,
        }),
        el('span', { className: 'cell-link' }, helpLink),
      );
      listEl.append(row);
    }
  }

  const filterText = activeCategory === 'all' ? '全部分类' : (rules.find((r) => r.categoryKey === activeCategory)?.categoryLabel ?? '');
  metaEl.innerHTML = '';
  metaEl.append(
    document.createTextNode('显示 '),
    el('strong', { text: String(items.length) }),
    document.createTextNode(` / ${rules.length} 条规则（${filterText}${query ? `，搜索“${query}”` : ''}）`),
  );
}

searchEl.addEventListener('input', instrumentHandler<Event>('rule-search-input', (event) => {
  query = (event.target as HTMLInputElement).value.trim().toLowerCase();
  renderList();
}));

async function bootstrap(): Promise<void> {
  try {
    const file = await fetchBatchFile<RuleBatchFile>(batch, 'rules');
    rules = file.rules;
    renderChips(buildFacets(rules));
    renderList();
    await nextAnimationFrame();
    markReady(rules.length);
  } catch (error) {
    renderError(error instanceof Error ? error.message : '规则配置加载失败');
    throw error;
  }
}

void bootstrap();
