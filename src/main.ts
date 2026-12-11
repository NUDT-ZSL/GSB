import './styles.css';
import { mergeFragments } from './core/merge';
import { createCard, createCategoryRows, createVerdictBanner } from './core/render';
import type { CorpusDataset, MergeReport } from './core/types';

interface DatasetMeta {
  id: string;
  label: string;
  hint: string;
}

const DATASETS: DatasetMeta[] = [
  { id: 'corpus-base-300', label: '基准 300', hint: '228 合法 + 72 对抗' },
  { id: 'corpus-ext-600', label: '扩展 600', hint: '498 合法 + 102 对抗' },
  { id: 'stress-300', label: '压力 300', hint: '单条最长 4000 字符' },
  { id: 'stress-600', label: '压力 600', hint: '600 条长文本' },
  { id: 'equiv-triples', label: '等价三元组', hint: '14 组三形态' },
];

interface DatasetResult {
  datasetId: string;
  report: MergeReport;
  fetchedMs: number;
  mergeMs: number;
  presentMs: number;
}

interface BenchStats {
  runs: number;
  samples: number;
  p50Ms: number;
  p95Ms: number;
  p99Ms: number;
  maxMs: number;
}

interface StudioApi {
  ready: Promise<void>;
  datasetIds: string[];
  loadDataset: (id: string) => Promise<DatasetResult>;
  runDataset: (id: string) => Promise<DatasetResult>;
  mergeRecords: (records: CorpusDataset['fragments'], origin?: string) => MergeReport;
  getReport: () => MergeReport | null;
  getCorpus: (id: string) => CorpusDataset | null;
  benchFragment: (id: string, runs?: number) => Promise<BenchStats>;
  firstReadableMs: number | null;
}

declare global {
  interface Window {
    __STUDIO__?: StudioApi;
    __scriptEvents?: unknown[];
  }
}

type FilterKind = 'all' | 'accept' | 'block';

const state: {
  currentId: string;
  corpus: Map<string, CorpusDataset>;
  report: MergeReport | null;
  filter: FilterKind;
  query: string;
  firstReadableMs: number | null;
} = {
  currentId: DATASETS[0].id,
  corpus: new Map(),
  report: null,
  filter: 'all',
  query: '',
  firstReadableMs: null,
};

function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function nextFrame(): Promise<void> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
  });
}

async function fetchDataset(id: string): Promise<CorpusDataset> {
  const cached = state.corpus.get(id);
  if (cached) return cached;
  const url = new URL(`data/${id}.json`, document.baseURI);
  const response = await fetch(url, { cache: 'no-store' });
  if (!response.ok) throw new Error(`语料加载失败 ${id}: HTTP ${response.status}`);
  const dataset = (await response.json()) as CorpusDataset;
  state.corpus.set(id, dataset);
  return dataset;
}

function applyCardFilters(): void {
  const query = state.query.trim().toLowerCase();
  const cards = document.querySelectorAll<HTMLElement>('.card[data-card-id]');
  for (const card of cards) {
    const decision = card.dataset.decision as FilterKind;
    const id = card.dataset.cardId ?? '';
    const matchFilter = state.filter === 'all' || decision === state.filter;
    const matchQuery = !query || id.toLowerCase().includes(query) || card.textContent?.toLowerCase().includes(query);
    card.hidden = !(matchFilter && matchQuery);
  }
  const visibleCount = document.querySelectorAll('.card[data-card-id]:not([hidden])').length;
  const counter = document.getElementById('visible-counter');
  if (counter) counter.textContent = `当前显示 ${visibleCount} 张卡片`;
}

async function loadDataset(id: string): Promise<DatasetResult> {
  const fetchStart = performance.now();
  const dataset = await fetchDataset(id);
  const fetchedMs = Number((performance.now() - fetchStart).toFixed(2));
  state.currentId = id;

  const mergeStart = performance.now();
  const report = mergeFragments(dataset.fragments, { origin: location.origin, datasetId: id });
  const mergeMs = Number((performance.now() - mergeStart).toFixed(3));
  state.report = report;

  const bannerSlot = document.getElementById('verdict-slot');
  const categorySlot = document.getElementById('category-slot');
  const cardsSlot = document.getElementById('cards-slot');
  const statsSlot = document.getElementById('batch-stats');
  if (!bannerSlot || !categorySlot || !cardsSlot || !statsSlot) {
    throw new Error('页面容器缺失');
  }

  bannerSlot.replaceChildren(createVerdictBanner(report));
  categorySlot.replaceChildren(createCategoryRows(report));

  const fragment = document.createDocumentFragment();
  for (const fragmentRecord of dataset.fragments) {
    const verdict = report.verdicts[fragmentRecord.id];
    if (!verdict) continue;
    fragment.appendChild(createCard(fragmentRecord, verdict));
  }
  cardsSlot.replaceChildren(fragment);

  statsSlot.replaceChildren(
    h('span', 'stat stat-total', `片段总数 ${report.total}`),
    h('span', 'stat stat-accept', `采信 ${report.accepted}`),
    h('span', 'stat stat-block', `挡下 ${report.blocked}`),
    h('span', 'stat stat-cat', `类目 ${report.categories.length}`),
    h('span', 'stat stat-ms', `核心合并 ${report.coreMergeMs} ms`),
  );

  for (const button of document.querySelectorAll<HTMLButtonElement>('[data-dataset]')) {
    button.classList.toggle('active', button.dataset.dataset === id);
  }

  applyCardFilters();
  const presentMs = Number((performance.now() - mergeStart).toFixed(2));
  await nextFrame();

  if (!state.firstReadableMs) {
    state.firstReadableMs = Number(performance.now().toFixed(1));
    document.documentElement.dataset.ready = 'true';
    const timing = h('span', 'ready-timing');
    timing.textContent = `首屏可读 ${state.firstReadableMs} ms（performance.now 口径）`;
    const readySlot = document.getElementById('ready-slot');
    readySlot?.appendChild(timing);
  }

  return { datasetId: id, report, fetchedMs, mergeMs, presentMs };
}

function buildShell(): void {
  const app = document.getElementById('app');
  if (!app) throw new Error('#app 不存在');
  app.replaceChildren();

  const header = h('header', 'topbar');
  const brand = h('div', 'brand');
  brand.appendChild(h('span', 'brand-seal', '墨'));
  const brandText = h('div', 'brand-text');
  brandText.appendChild(h('h1', '', '墨匣漫画 · 合稿台'));
  brandText.appendChild(h('p', '', '分镜注记合并 · 气泡文字 / 拟声 / 跨页箭头 / 参考图核对 · 采信裁定与类目归并'));
  brand.appendChild(brandText);
  header.appendChild(brand);
  const securityBadge = h('div', 'security-badge', '白名单方言解析 · 文本节点渲染 · CSP 防护');
  header.appendChild(securityBadge);
  app.appendChild(header);

  const toolbar = h('section', 'toolbar');
  const datasetGroup = h('div', 'dataset-group');
  datasetGroup.appendChild(h('span', 'toolbar-label', '本期语料'));
  for (const meta of DATASETS) {
    const button = h('button', 'dataset-btn', meta.label) as HTMLButtonElement;
    button.type = 'button';
    button.dataset.dataset = meta.id;
    button.title = meta.hint;
    button.addEventListener('click', () => {
      void loadDataset(meta.id).catch((error) => showFatal(error));
    });
    datasetGroup.appendChild(button);
  }
  toolbar.appendChild(datasetGroup);

  const filterGroup = h('div', 'filter-group');
  filterGroup.appendChild(h('span', 'toolbar-label', '逐条裁定'));
  for (const [kind, label] of [
    ['all', '全部'],
    ['accept', '采信'],
    ['block', '退回'],
  ] as Array<[FilterKind, string]>) {
    const button = h('button', 'filter-btn', label) as HTMLButtonElement;
    button.type = 'button';
    button.dataset.filter = kind;
    if (kind === 'all') button.classList.add('active');
    button.addEventListener('click', () => {
      state.filter = kind;
      for (const item of document.querySelectorAll<HTMLButtonElement>('.filter-btn')) {
        item.classList.toggle('active', item.dataset.filter === kind);
      }
      applyCardFilters();
    });
    filterGroup.appendChild(button);
  }
  const search = h('input', 'search-input') as HTMLInputElement;
  search.type = 'search';
  search.placeholder = '按片段编号或文字筛选';
  search.addEventListener('input', () => {
    state.query = search.value;
    applyCardFilters();
  });
  filterGroup.appendChild(search);
  toolbar.appendChild(filterGroup);

  const actions = h('div', 'action-group');
  const rerun = h('button', 'primary-btn', '重新合并本期') as HTMLButtonElement;
  rerun.type = 'button';
  rerun.addEventListener('click', () => {
    state.corpus.delete(state.currentId);
    void loadDataset(state.currentId).catch((error) => showFatal(error));
  });
  actions.appendChild(rerun);
  const readySlot = h('span', 'ready-slot');
  actions.appendChild(readySlot);
  toolbar.appendChild(actions);
  app.appendChild(toolbar);

  const stats = h('section', 'batch-stats') as HTMLElement;
  stats.id = 'batch-stats';
  app.appendChild(stats);

  const layout = h('main', 'layout');

  const mainColumn = h('section', 'main-column');
  const verdictSlot = h('div', 'verdict-slot');
  verdictSlot.id = 'verdict-slot';
  mainColumn.appendChild(verdictSlot);
  const cardsHead = h('div', 'cards-head');
  cardsHead.appendChild(h('h2', '', '合稿卡片（按提交顺序）'));
  const visibleCounter = h('span', 'visible-counter', '当前显示 0 张卡片');
  visibleCounter.id = 'visible-counter';
  cardsHead.appendChild(visibleCounter);
  cardsHead.id = 'cards-head-meta';
  mainColumn.appendChild(cardsHead);
  const cardsSlot = h('div', 'cards-slot');
  cardsSlot.id = 'cards-slot';
  mainColumn.appendChild(cardsSlot);
  layout.appendChild(mainColumn);

  const aside = h('aside', 'side-column');
  const categoryPanel = h('section', 'panel category-panel');
  categoryPanel.appendChild(h('h2', 'panel-title', '越界类目归并清单'));
  categoryPanel.appendChild(
    h('p', 'panel-hint', '同一越界原因在同一期内归并为一条；点击片段编号可定位卡片，责编据此请作画团队只改该帧重提。'),
  );
  const categorySlot = h('div', 'category-slot');
  categorySlot.id = 'category-slot';
  categoryPanel.appendChild(categorySlot);
  aside.appendChild(categoryPanel);

  const securityPanel = h('section', 'panel security-panel');
  securityPanel.appendChild(h('h2', 'panel-title', '页面安全状态'));
  const securityLines = h('ul', 'security-lines');
  securityLines.appendChild(h('li', '', '网络出口：仅合稿页同源 /data 与 /ref 资源'));
  securityLines.appendChild(h('li', '', '脚本来源：仅本站构建产物，CSP 禁止内联脚本'));
  securityLines.appendChild(h('li', '', '片段内容：全部经白名单方言解析与文本节点渲染'));
  const sensorLine = h('li', 'sensor-line', '脚本执行传感器：由真实浏览器验收注入计数');
  securityLines.appendChild(sensorLine);
  securityPanel.appendChild(securityLines);
  aside.appendChild(securityPanel);

  layout.appendChild(aside);
  app.appendChild(layout);

  app.addEventListener('click', (event) => {
    const target = event.target as HTMLElement | null;
    const chip = target?.closest<HTMLElement>('[data-jump-id]');
    if (!chip) return;
    const id = chip.dataset.jumpId;
    const card = document.querySelector<HTMLElement>(`.card[data-card-id="${CSS.escape(id ?? '')}"]`);
    if (!card) return;
    if (card.hidden) {
      state.filter = 'all';
      for (const item of document.querySelectorAll<HTMLButtonElement>('.filter-btn')) {
        item.classList.toggle('active', item.dataset.filter === 'all');
      }
      applyCardFilters();
    }
    card.scrollIntoView({ behavior: 'smooth', block: 'center' });
    card.classList.add('card-flash');
    window.setTimeout(() => card.classList.remove('card-flash'), 1600);
  });
}

function showFatal(error: unknown): void {
  const app = document.getElementById('app');
  const message = error instanceof Error ? error.message : String(error);
  const box = h('div', 'fatal-box', `合稿台载入失败：${message}`);
  app?.prepend(box);
  console.error('[studio] fatal', error);
}

async function benchFragment(id: string, runs = 5): Promise<BenchStats> {
  const dataset = await fetchDataset(id);
  const samples: number[] = [];
  for (let run = 0; run < runs; run += 1) {
    for (const fragment of dataset.fragments) {
      const start = performance.now();
      mergeFragments([fragment], { origin: location.origin, datasetId: id });
      samples.push(performance.now() - start);
    }
  }
  const sorted = [...samples].sort((a, b) => a - b);
  const quantile = (q: number): number => {
    const index = Math.min(sorted.length - 1, Math.ceil(q * sorted.length) - 1);
    return Number(sorted[index].toFixed(4));
  };
  return {
    runs,
    samples: samples.length,
    p50Ms: quantile(0.5),
    p95Ms: quantile(0.95),
    p99Ms: quantile(0.99),
    maxMs: Number(sorted[sorted.length - 1].toFixed(4)),
  };
}

const ready = (async () => {
  buildShell();
  await loadDataset(DATASETS[0].id);
})();

window.__STUDIO__ = {
  ready,
  datasetIds: DATASETS.map((item) => item.id),
  loadDataset,
  runDataset: loadDataset,
  mergeRecords: (records, origin) =>
    mergeFragments(records, { origin: origin ?? location.origin, datasetId: 'inline' }),
  getReport: () => state.report,
  getCorpus: (id) => state.corpus.get(id) ?? null,
  benchFragment,
  get firstReadableMs() {
    return state.firstReadableMs;
  },
};

void ready.catch(showFatal);
