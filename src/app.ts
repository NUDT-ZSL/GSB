import { adjudicateFragment } from './core/adjudicate.js';
import {
  collectSecurityEvidence,
  inspectDomNode,
  normalizeStructure,
  renderNode,
  renderPlacementElement,
  type SecurityEvidence,
} from './core/dom.js';
import { percentile, stableFingerprint } from './core/location.js';
import type {
  AdjudicationResult,
  CorpusFile,
  FragmentSource,
  IssueCategory,
  Placement,
  PlacementResult,
  Scale,
  Verdict,
} from './core/types.js';

type OrderMode = 'canonical' | 'reverse' | 'shuffle';
type VerdictFilter = Verdict | 'all';

interface DeskState {
  profile: Scale;
  fragments: FragmentSource[];
  fragmentsById: Map<string, FragmentSource>;
  results: Map<string, AdjudicationResult>;
  durations: number[];
  order: string[];
  filteredIds: string[];
  orderMode: OrderMode;
  verdictFilter: VerdictFilter;
  query: string;
  page: number;
  pageSize: number;
  depthLimit: number;
  readyAtMs: number | null;
  paintedAtMs: number | null;
  domMismatchCount: number;
  placementMatrix: PlacementMatrixSnapshot | null;
}

interface PlacementMatrixSnapshot {
  tested: number;
  mismatches: Array<{ id: string; placement: Placement; reason: string }>;
  security: SecurityEvidence;
}

export interface DeskSnapshot {
  profile: Scale;
  total: number;
  counts: Record<Verdict, number>;
  categoryCounts: Record<IssueCategory, number>;
  returned: number;
  releasePlusReturned: number;
  orderMode: OrderMode;
  depthLimit: number;
  page: number;
  pageSize: number;
  filteredTotal: number;
  visibleCards: number;
  readyAtMs: number | null;
  paintedAtMs: number | null;
  p95AdjudicationMs: number;
  maxAdjudicationMs: number;
  fingerprint: string;
  domMismatchCount: number;
  security: SecurityEvidence;
  placementMatrix: PlacementMatrixSnapshot | null;
}

export interface CompactAdjudication {
  id: string;
  verdict: Verdict;
  categories: IssueCategory[];
  fingerprint: string;
  maxDepth: number;
  placements: Record<Placement, {
    applicable: boolean;
    flattened: boolean;
    visibleText: string;
    imageAlts: string[];
    linkTargets: string[];
  }>;
}

export interface DeskApi {
  snapshot: () => DeskSnapshot;
  loadProfile: (profile: Scale, orderMode?: OrderMode) => Promise<DeskSnapshot>;
  loadBatch: (batch: CorpusFile | FragmentSource[], orderMode?: OrderMode) => DeskSnapshot;
  getFragment: (id: string) => FragmentSource | null;
  getAdjudication: (id: string) => AdjudicationResult | null;
  getCompactResults: () => CompactAdjudication[];
  getVerdictMap: () => Record<string, { verdict: Verdict; fingerprint: string; categories: IssueCategory[] }>;
  runPlacementMatrix: (ids?: string[]) => PlacementMatrixSnapshot;
  setDepthLimit: (limit: number) => DeskSnapshot;
  applyFilters: (filters: { verdict?: VerdictFilter; query?: string }) => void;
  goToPage: (page: number) => void;
  exportReport: () => void;
}

declare global {
  interface Window {
    __SPECIES_DESK__?: DeskApi;
  }
}

const PLACEMENTS: Placement[] = ['editor', 'entry', 'embed'];
const PAGE_SIZE = 24;

const PLACEMENT_LABELS: Record<Placement, string> = {
  editor: '编辑端预览',
  entry: '发布页条目正文',
  embed: '识别键说明嵌入容器',
};

const PLACEMENT_HINTS: Record<Placement, string> = {
  editor: '站点编辑端，支持受控行内标记、站内链接、图片和内嵌矢量。',
  entry: '对外发布页正文，与编辑端共享净化树，但按页面深度上限承载。',
  embed: '识别键说明的只读嵌入容器，不保留内联样式与矢量图标。',
};

const VERDICT_LABELS: Record<Verdict, string> = {
  release: '可发布',
  rewrite: '需改写',
  reject: '退回重写',
};

const CATEGORY_LABELS: Record<IssueCategory, string> = {
  'link-protocol': '异常链接协议',
  'attribute-boundary': '属性边界越界',
  'inline-vector': '内嵌矢量内容承载不当',
  'text-attribution': '可见文字归属错误',
};

function create<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state += 0x6d2b79f5;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

function orderIds(fragments: FragmentSource[], mode: OrderMode): string[] {
  const ids = fragments.map((fragment) => fragment.id);
  if (mode === 'canonical') return ids;
  if (mode === 'reverse') return [...ids].reverse();
  const random = mulberry32(20261211 + fragments.length * 7919);
  const shuffled = [...ids];
  for (let index = shuffled.length - 1; index > 0; index -= 1) {
    const swap = Math.floor(random() * (index + 1));
    [shuffled[index], shuffled[swap]] = [shuffled[swap], shuffled[index]];
  }
  return shuffled;
}

function isCorpusFile(value: CorpusFile | FragmentSource[]): value is CorpusFile {
  return !Array.isArray(value) && Array.isArray(value.fragments);
}

function sameArray(left: string[], right: string[]): boolean {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}

export async function mountDesk(root: HTMLElement): Promise<void> {
  const initialScale: Scale = new URLSearchParams(window.location.search).get('scale') === 'triple' ? 'triple' : 'base';
  const state: DeskState = {
    profile: initialScale,
    fragments: [],
    fragmentsById: new Map(),
    results: new Map(),
    durations: [],
    order: [],
    filteredIds: [],
    orderMode: 'canonical',
    verdictFilter: 'all',
    query: '',
    page: 1,
    pageSize: PAGE_SIZE,
    depthLimit: 8,
    readyAtMs: null,
    paintedAtMs: null,
    domMismatchCount: 0,
    placementMatrix: null,
  };

  root.innerHTML = '';
  const shell = buildShell();
  root.appendChild(shell);

  const list = shell.querySelector<HTMLDivElement>('#fragment-list')!;
  const summary = shell.querySelector<HTMLDivElement>('#summary-cards')!;
  const status = shell.querySelector<HTMLParagraphElement>('#status-line')!;
  const scaleSelect = shell.querySelector<HTMLSelectElement>('#scale-select')!;
  const orderSelect = shell.querySelector<HTMLSelectElement>('#order-select')!;
  const depthSelect = shell.querySelector<HTMLSelectElement>('#depth-select')!;
  const filterBar = shell.querySelector<HTMLDivElement>('#verdict-filters')!;
  const searchInput = shell.querySelector<HTMLInputElement>('#search-input')!;
  const pageLabel = shell.querySelector<HTMLSpanElement>('#page-label')!;
  const prevButton = shell.querySelector<HTMLButtonElement>('#prev-page')!;
  const nextButton = shell.querySelector<HTMLButtonElement>('#next-page')!;
  const exportButton = shell.querySelector<HTMLButtonElement>('#export-button')!;
  const matrixButton = shell.querySelector<HTMLButtonElement>('#matrix-button')!;
  const reloadButton = shell.querySelector<HTMLButtonElement>('#reload-button')!;
  const buildLine = shell.querySelector<HTMLElement>('#build-line')!;

  scaleSelect.value = initialScale;
  depthSelect.value = String(state.depthLimit);

  filterBar.addEventListener('click', (event) => {
    const button = (event.target as HTMLElement).closest<HTMLButtonElement>('[data-verdict-filter]');
    if (!button) return;
    state.verdictFilter = button.dataset.verdictFilter as VerdictFilter;
    state.page = 1;
    applyFilters();
  });
  searchInput.addEventListener('input', () => {
    state.query = searchInput.value.trim().toLowerCase();
    state.page = 1;
    applyFilters();
  });
  scaleSelect.addEventListener('change', () => {
    void loadProfile(scaleSelect.value as Scale, state.orderMode);
  });
  orderSelect.addEventListener('change', () => {
    state.orderMode = orderSelect.value as OrderMode;
    void loadProfile(state.profile, state.orderMode);
  });
  depthSelect.addEventListener('change', () => {
    setDepthLimit(Number(depthSelect.value));
  });
  prevButton.addEventListener('click', () => goToPage(state.page - 1));
  nextButton.addEventListener('click', () => goToPage(state.page + 1));
  exportButton.addEventListener('click', exportReport);
  matrixButton.addEventListener('click', () => {
    const result = runPlacementMatrix();
    status.textContent = `三处承载矩阵核对 ${result.tested} 个位置；不一致 ${result.mismatches.length}；站外请求 ${result.security.externalUrls.length}；脚本 ${result.security.scriptElements}。`;
  });
  reloadButton.addEventListener('click', () => {
    void loadProfile(state.profile, state.orderMode);
  });

  const api: DeskApi = {
    snapshot: buildSnapshot,
    loadProfile: async (profile, orderMode = 'canonical') => loadProfile(profile, orderMode),
    loadBatch: (batch, orderMode = 'canonical') => loadBatch(batch, orderMode),
    getFragment: (id) => state.fragmentsById.get(id) ?? null,
    getAdjudication: (id) => state.results.get(id) ?? null,
    getCompactResults: () => [...state.results.values()].map((result) => ({
      id: result.id,
      verdict: result.verdict,
      categories: [...new Set(result.issues.map((issue) => issue.category))],
      fingerprint: result.fingerprint,
      maxDepth: result.maxDepth,
      placements: Object.fromEntries(PLACEMENTS.map((placement) => [
        placement,
        {
          applicable: result.placements[placement].applicable,
          flattened: result.placements[placement].flattened,
          visibleText: result.placements[placement].visibleText,
          imageAlts: result.placements[placement].imageAlts,
          linkTargets: result.placements[placement].linkTargets,
        },
      ])) as CompactAdjudication['placements'],
    })),
    getVerdictMap: () => Object.fromEntries([...state.results].map(([id, result]) => [
      id,
      {
        verdict: result.verdict,
        fingerprint: result.fingerprint,
        categories: [...new Set(result.issues.map((issue) => issue.category))],
      },
    ])),
    runPlacementMatrix: (ids) => runPlacementMatrix(ids),
    setDepthLimit: (limit) => setDepthLimit(limit),
    applyFilters: (filters) => {
      if (filters.verdict) state.verdictFilter = filters.verdict;
      if (filters.query !== undefined) {
        state.query = filters.query.trim().toLowerCase();
        searchInput.value = filters.query;
      }
      state.page = 1;
      applyFilters();
    },
    goToPage: (page) => goToPage(page),
    exportReport,
  };
  window.__SPECIES_DESK__ = api;

  async function loadProfile(profile: Scale, orderMode: OrderMode): Promise<DeskSnapshot> {
    status.textContent = `正在载入 ${profile === 'base' ? '1000 条基准档' : '3000 条三倍档'} 本地片段…`;
    const response = await fetch(`/data/fragments-${profile}.json`, { cache: 'no-store' });
    if (!response.ok) throw new Error(`片段数据加载失败：HTTP ${response.status}`);
    const corpus = (await response.json()) as CorpusFile;
    return loadBatch(corpus, orderMode);
  }

  function loadBatch(batch: CorpusFile | FragmentSource[], orderMode: OrderMode): DeskSnapshot {
    const corpus: CorpusFile = isCorpusFile(batch)
      ? batch
      : {
          profile: state.profile,
          generatedAt: '',
          baselineCommit: '',
          recordId: '',
          count: batch.length,
          fragments: batch,
        };
    state.profile = corpus.profile;
    state.orderMode = orderMode;
    state.fragments = corpus.fragments;
    state.fragmentsById = new Map(corpus.fragments.map((fragment) => [fragment.id, fragment]));
    state.results.clear();
    state.durations = [];
    state.order = orderIds(corpus.fragments, orderMode);
    state.page = 1;
    state.domMismatchCount = 0;
    state.placementMatrix = null;
    scaleSelect.value = corpus.profile;
    orderSelect.value = orderMode;
    buildLine.textContent = `构建基线 ${corpus.baselineCommit || '未知'} · 反馈记录 ${corpus.recordId || '—'} · 当前批次 ${corpus.profile} · 源映射已关闭`;

    const options = { editorMaxDepth: 64, entryMaxDepth: state.depthLimit, embedMaxDepth: Math.min(5, state.depthLimit) };
    for (const fragment of corpus.fragments) {
      const started = performance.now();
      const result = adjudicateFragment(fragment, options);
      state.durations.push(performance.now() - started);
      state.results.set(fragment.id, result);
    }
    applyFilters();
    state.readyAtMs = performance.now();
    document.documentElement.dataset.ready = 'true';
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        state.paintedAtMs = performance.now();
        document.documentElement.dataset.painted = 'true';
      });
    });
    status.textContent = `已可交互 · ${corpus.count} 条片段完成净化与归属裁定；当前页 ${state.filteredIds.length} 条命中，显示 ${Math.min(PAGE_SIZE, state.filteredIds.length)} 条。`;
    return buildSnapshot();
  }

  function applyFilters(): void {
    state.filteredIds = state.order.filter((id) => {
      const fragment = state.fragmentsById.get(id);
      const result = state.results.get(id);
      if (!fragment || !result) return false;
      if (state.verdictFilter !== 'all' && result.verdict !== state.verdictFilter) return false;
      if (!state.query) return true;
      const haystack = `${fragment.id} ${fragment.title} ${fragment.kind} ${fragment.text} ${result.issues.map((issue) => `${issue.code} ${issue.category} ${issue.message} ${issue.location.token}`).join(' ')}`.toLowerCase();
      return haystack.includes(state.query);
    });
    const maxPage = Math.max(1, Math.ceil(state.filteredIds.length / PAGE_SIZE));
    state.page = Math.min(Math.max(1, state.page), maxPage);
    renderSummary();
    renderPage();
    updateFilterButtons();
  }

  function renderPage(): void {
    list.innerHTML = '';
    const start = (state.page - 1) * PAGE_SIZE;
    const ids = state.filteredIds.slice(start, start + PAGE_SIZE);
    for (const id of ids) {
      const fragment = state.fragmentsById.get(id);
      const result = state.results.get(id);
      if (!fragment || !result) continue;
      list.appendChild(createFragmentCard(fragment, result));
    }
    if (ids.length === 0) {
      list.appendChild(create('p', 'empty-state', '当前筛选没有命中片段。调整筛选条件或重新载入语料。'));
    }
    const maxPage = Math.max(1, Math.ceil(state.filteredIds.length / PAGE_SIZE));
    pageLabel.textContent = `第 ${state.page} / ${maxPage} 页 · 命中 ${state.filteredIds.length} / ${state.results.size} 条`;
    prevButton.disabled = state.page <= 1;
    nextButton.disabled = state.page >= maxPage;
    state.domMismatchCount = verifyPageDom();
  }

  function renderSummary(): void {
    const counts: Record<Verdict, number> = { release: 0, rewrite: 0, reject: 0 };
    const categories: Record<IssueCategory, number> = {
      'link-protocol': 0,
      'attribute-boundary': 0,
      'inline-vector': 0,
      'text-attribution': 0,
    };
    for (const result of state.results.values()) {
      counts[result.verdict] += 1;
      for (const issue of result.issues) categories[issue.category] += 1;
    }
    const cards: Array<{ label: string; value: number; className: string; hint: string }> = [
      { label: '片段总数', value: state.results.size, className: 'summary-total', hint: state.profile === 'base' ? '基准档' : '三倍档' },
      { label: '可发布', value: counts.release, className: 'summary-release', hint: '直接进入公开承载' },
      { label: '需改写', value: counts.rewrite, className: 'summary-rewrite', hint: '按定位修正后可发布' },
      { label: '退回重写', value: counts.reject, className: 'summary-reject', hint: '活动内容或载入行为' },
      { label: '放行+退回', value: counts.release + counts.rewrite + counts.reject, className: 'summary-conserved', hint: '与本批总数守恒' },
      { label: '链接协议', value: categories['link-protocol'], className: 'summary-link', hint: '问题实例数' },
      { label: '属性边界', value: categories['attribute-boundary'], className: 'summary-boundary', hint: '问题实例数' },
      { label: '内嵌矢量', value: categories['inline-vector'], className: 'summary-vector', hint: '问题实例数' },
      { label: '文字归属', value: categories['text-attribution'], className: 'summary-text', hint: '问题实例数' },
    ];
    summary.innerHTML = '';
    for (const card of cards) {
      const item = create('div', `summary-card ${card.className}`);
      item.append(
        create('strong', 'summary-value', String(card.value)),
        create('span', 'summary-label', card.label),
        create('small', 'summary-hint', card.hint),
      );
      summary.appendChild(item);
    }
  }

  function createFragmentCard(fragment: FragmentSource, result: AdjudicationResult): HTMLElement {
    const card = create('article', `fragment-card verdict-${result.verdict}`);
    card.dataset.fragmentId = fragment.id;
    card.dataset.verdict = result.verdict;
    card.dataset.fingerprint = result.fingerprint;

    const header = create('header', 'fragment-header');
    const identity = create('div', 'fragment-identity');
    identity.append(
      create('h2', 'fragment-id', fragment.id),
      create('p', 'fragment-title', `${fragment.title} · ${fragment.kind} · 最大层数 ${result.maxDepth}`),
    );
    const badges = create('div', 'fragment-badges');
    badges.append(
      create('span', `verdict-badge verdict-${result.verdict}`, VERDICT_LABELS[result.verdict]),
      create('span', 'fingerprint-badge', `指纹 ${result.fingerprint}`),
    );
    header.append(identity, badges);
    card.appendChild(header);

    const source = create('div', 'fragment-source');
    source.append(
      create('span', 'source-label', '原片段'),
      create('code', 'source-text', fragment.text.length > 0 ? fragment.text : '(空片段)'),
    );
    card.appendChild(source);

    const placementGrid = create('div', 'placement-grid');
    for (const placement of PLACEMENTS) {
      placementGrid.appendChild(createPlacementPane(placement, result.placements[placement], fragment.id));
    }
    card.appendChild(placementGrid);

    const evidence = create('section', 'evidence-block');
    const evidenceTitle = create('h3', 'section-title', '可定位依据');
    evidence.appendChild(evidenceTitle);
    if (result.issues.length === 0) {
      evidence.appendChild(create('p', 'clean-note', '无问题命中：可见文字、图片替代文本与链接目标均保持在该片段自己的承载边界内。'));
    } else {
      const issueList = create('ol', 'issue-list');
      for (const issue of result.issues) {
        const item = create('li', `issue-item issue-${issue.category} severity-${issue.severity}`);
        const title = create('div', 'issue-title');
        title.append(
          create('span', 'issue-category', CATEGORY_LABELS[issue.category]),
          create('code', 'issue-code', issue.code),
          create('span', 'issue-location', `第 ${issue.location.line} 行第 ${issue.location.column} 列 · 偏移 ${issue.location.offsetStart}-${issue.location.offsetEnd}`),
        );
        item.append(
          title,
          create('p', 'issue-message', issue.message),
          create('p', 'issue-token', `片段内位置：${issue.location.token}`),
          create('p', 'issue-suggestion', `志愿者修正：${issue.suggestion}`),
        );
        issueList.appendChild(item);
      }
      evidence.appendChild(issueList);
    }
    card.appendChild(evidence);

    const structure = create('details', 'structure-block');
    structure.appendChild(create('summary', undefined, '净化后的节点结构（编辑端 canonical tree）'));
    structure.appendChild(create('pre', 'structure-json', JSON.stringify(result.canonical.root, null, 2)));
    card.appendChild(structure);

    return card;
  }

  function createPlacementPane(placement: Placement, result: PlacementResult, fragmentId: string): HTMLElement {
    const pane = create('section', `placement-pane placement-${placement}`);
    pane.dataset.placement = placement;
    pane.dataset.fragmentId = fragmentId;
    pane.dataset.applicable = String(result.applicable);

    const header = create('header', 'placement-header');
    const heading = create('div');
    heading.append(
      create('h3', 'placement-title', PLACEMENT_LABELS[placement]),
      create('p', 'placement-hint', PLACEMENT_HINTS[placement]),
    );
    header.append(
      heading,
      create('span', `applicability-badge ${result.applicable ? 'is-applicable' : 'is-inapplicable'}`, result.applicable ? '位置适用' : '位置不适用'),
    );
    pane.appendChild(header);

    const preview = create('div', `placement-preview preview-${placement}`);
    preview.dataset.previewFor = fragmentId;
    preview.appendChild(renderPlacementElement(result, placement));
    pane.appendChild(preview);

    const metrics = create('dl', 'placement-metrics');
    const addMetric = (label: string, value: string): void => {
      metrics.append(create('dt', undefined, label), create('dd', undefined, value));
    };
    addMetric('可见文字', result.visibleText.length > 0 ? result.visibleText : '(无可见文字)');
    addMetric('图片替代文本', result.imageAlts.length > 0 ? result.imageAlts.map((alt) => JSON.stringify(alt)).join(' · ') : '(无)');
    addMetric('链接目标', result.linkTargets.length > 0 ? result.linkTargets.join(' · ') : '(无)');
    addMetric('承载说明', result.reason);
    pane.appendChild(metrics);
    return pane;
  }

  function verifyPageDom(): number {
    let mismatches = 0;
    for (const pane of list.querySelectorAll<HTMLElement>('.placement-pane')) {
      const fragmentId = pane.dataset.fragmentId;
      const placement = pane.dataset.placement as Placement;
      if (!fragmentId || !placement) {
        mismatches += 1;
        continue;
      }
      const result = state.results.get(fragmentId)?.placements[placement];
      const host = pane.querySelector<HTMLElement>(`.rendered-placement[data-placement="${placement}"]`);
      if (!result || !host) {
        mismatches += 1;
        continue;
      }
      const text = host.textContent ?? '';
      const alts = Array.from(host.querySelectorAll('img')).map((image) => image.getAttribute('alt') ?? '');
      const links = Array.from(host.querySelectorAll('a[href]')).map((anchor) => anchor.getAttribute('href') ?? '');
      if (text !== result.visibleText || !sameArray(alts, result.imageAlts) || !sameArray(links, result.linkTargets)) {
        mismatches += 1;
      }
      const structure = inspectDomNode(host.firstElementChild ?? host);
      if (JSON.stringify(normalizeStructure(structure)) !== JSON.stringify(normalizeStructure(result.root))) {
        mismatches += 1;
      }
    }
    return mismatches;
  }

  function buildSnapshot(): DeskSnapshot {
    const counts: Record<Verdict, number> = { release: 0, rewrite: 0, reject: 0 };
    const categoryCounts: Record<IssueCategory, number> = {
      'link-protocol': 0,
      'attribute-boundary': 0,
      'inline-vector': 0,
      'text-attribution': 0,
    };
    for (const result of state.results.values()) {
      counts[result.verdict] += 1;
      for (const issue of result.issues) categoryCounts[issue.category] += 1;
    }
    const sorted = [...state.durations].sort((left, right) => left - right);
    return {
      profile: state.profile,
      total: state.results.size,
      counts,
      categoryCounts,
      returned: counts.rewrite + counts.reject,
      releasePlusReturned: counts.release + counts.rewrite + counts.reject,
      orderMode: state.orderMode,
      depthLimit: state.depthLimit,
      page: state.page,
      pageSize: state.pageSize,
      filteredTotal: state.filteredIds.length,
      visibleCards: list.querySelectorAll('.fragment-card').length,
      readyAtMs: state.readyAtMs,
      paintedAtMs: state.paintedAtMs,
      p95AdjudicationMs: Number(percentile(sorted, 0.95).toFixed(4)),
      maxAdjudicationMs: Number((sorted.at(-1) ?? 0).toFixed(4)),
      fingerprint: stableFingerprint([...state.results.keys()].sort().map((id) => state.results.get(id)?.fingerprint ?? '').join('|')),
      domMismatchCount: state.domMismatchCount,
      security: collectSecurityEvidence(list, window.location.origin),
      placementMatrix: state.placementMatrix,
    };
  }

  function runPlacementMatrix(ids?: string[]): PlacementMatrixSnapshot {
    const selected = ids ?? [...state.results.keys()];
    const mismatches: PlacementMatrixSnapshot['mismatches'] = [];
    let tested = 0;
    const aggregate: SecurityEvidence = {
      scriptElements: 0,
      eventAttributes: 0,
      externalUrls: [],
      dangerousUrls: [],
      externalElements: [],
    };
    for (const id of selected) {
      const result = state.results.get(id);
      if (!result) continue;
      for (const placement of PLACEMENTS) {
        const expected = result.placements[placement];
        const host = document.createElement('div');
        host.appendChild(renderNode(expected.root));
        tested += 1;
        const text = host.textContent ?? '';
        const alts = Array.from(host.querySelectorAll('img')).map((image) => image.getAttribute('alt') ?? '');
        const links = Array.from(host.querySelectorAll('a[href]')).map((anchor) => anchor.getAttribute('href') ?? '');
        if (text !== expected.visibleText) mismatches.push({ id, placement, reason: `可见文字 ${JSON.stringify(text)} != ${JSON.stringify(expected.visibleText)}` });
        if (!sameArray(alts, expected.imageAlts)) mismatches.push({ id, placement, reason: `替代文本 ${JSON.stringify(alts)} != ${JSON.stringify(expected.imageAlts)}` });
        if (!sameArray(links, expected.linkTargets)) mismatches.push({ id, placement, reason: `链接目标 ${JSON.stringify(links)} != ${JSON.stringify(expected.linkTargets)}` });
        const evidence = collectSecurityEvidence(host, window.location.origin);
        aggregate.scriptElements += evidence.scriptElements;
        aggregate.eventAttributes += evidence.eventAttributes;
        aggregate.externalUrls.push(...evidence.externalUrls);
        aggregate.dangerousUrls.push(...evidence.dangerousUrls);
        aggregate.externalElements.push(...evidence.externalElements);
        if (evidence.scriptElements > 0 || evidence.eventAttributes > 0 || evidence.externalUrls.length > 0 || evidence.dangerousUrls.length > 0) {
          mismatches.push({ id, placement, reason: `安全证据 script=${evidence.scriptElements} event=${evidence.eventAttributes} external=${evidence.externalUrls.length} dangerous=${evidence.dangerousUrls.length}` });
        }
      }
    }
    aggregate.externalUrls = [...new Set(aggregate.externalUrls)];
    aggregate.dangerousUrls = [...new Set(aggregate.dangerousUrls)];
    state.placementMatrix = { tested, mismatches, security: aggregate };
    return state.placementMatrix;
  }

  function setDepthLimit(limit: number): DeskSnapshot {
    const previous = new Map([...state.results].map(([id, result]) => [id, result.verdict]));
    state.depthLimit = limit;
    depthSelect.value = String(limit);
    state.results.clear();
    state.durations = [];
    const options = { editorMaxDepth: 64, entryMaxDepth: limit, embedMaxDepth: Math.min(5, limit) };
    for (const fragment of state.fragments) {
      const started = performance.now();
      const result = adjudicateFragment(fragment, options);
      state.durations.push(performance.now() - started);
      state.results.set(fragment.id, result);
    }
    let flips = 0;
    for (const [id, verdict] of previous) {
      if (state.results.get(id)?.verdict !== verdict) flips += 1;
    }
    applyFilters();
    status.textContent = `内层标记上限已收紧为 ${limit}；裁定类别翻转 ${flips} 条（允许只在“位置不适用/可发布”之间移动）。`;
    return buildSnapshot();
  }

  function goToPage(page: number): void {
    const maxPage = Math.max(1, Math.ceil(state.filteredIds.length / PAGE_SIZE));
    state.page = Math.min(Math.max(1, page), maxPage);
    renderPage();
  }

  function updateFilterButtons(): void {
    filterBar.querySelectorAll<HTMLButtonElement>('[data-verdict-filter]').forEach((button) => {
      button.classList.toggle('active', button.dataset.verdictFilter === state.verdictFilter);
    });
  }

  function exportReport(): void {
    const report = {
      exportedAt: new Date().toISOString(),
      snapshot: buildSnapshot(),
      adjudications: [...state.results.values()],
    };
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `species-fragment-adjudication-${state.profile}.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  }

  function buildShell(): HTMLElement {
    const shell = create('div', 'app-shell');
    shell.innerHTML = `
      <header class="site-header">
        <div class="header-inner">
          <div class="title-block">
            <p class="eyebrow">科普图鉴 · 物种简介片段净化与承载归属</p>
            <h1>简介片段三处承载核对台</h1>
            <p class="subtitle">同一片段分别落入编辑端预览、发布页正文与识别键说明嵌入容器；逐条核对可见文字、图片替代文本、链接目标、净化结构与可定位准入依据。</p>
            <p class="build-line" id="build-line">正在载入构建基线…</p>
          </div>
          <div class="control-block">
            <label class="control">语料规模
              <select id="scale-select">
                <option value="base">基准档 · 1000 条</option>
                <option value="triple">三倍档 · 3000 条</option>
              </select>
            </label>
            <label class="control">提交顺序
              <select id="order-select">
                <option value="canonical">原始顺序</option>
                <option value="reverse">逆序</option>
                <option value="shuffle">固定乱序</option>
              </select>
            </label>
            <label class="control">内层标记上限
              <select id="depth-select">
                <option value="12">12 层</option>
                <option value="8" selected>8 层</option>
                <option value="5">5 层</option>
                <option value="3">3 层</option>
              </select>
            </label>
            <div class="button-row">
              <button id="matrix-button" type="button" class="button primary">核对三处承载矩阵</button>
              <button id="export-button" type="button" class="button secondary">导出本批 JSON</button>
              <button id="reload-button" type="button" class="button ghost">重新载入</button>
            </div>
          </div>
        </div>
      </header>
      <main>
        <section class="summary-grid" id="summary-cards" aria-label="裁定摘要"></section>
        <section class="toolbar" aria-label="筛选与分页">
          <div class="verdict-filters" id="verdict-filters">
            <button type="button" class="filter-button active" data-verdict-filter="all">全部</button>
            <button type="button" class="filter-button" data-verdict-filter="release">可发布</button>
            <button type="button" class="filter-button" data-verdict-filter="rewrite">需改写</button>
            <button type="button" class="filter-button" data-verdict-filter="reject">退回重写</button>
          </div>
          <label class="search-control">检索片段
            <input id="search-input" type="search" placeholder="编号、标题、正文、问题代码或位置 token" autocomplete="off" />
          </label>
          <div class="pager">
            <button id="prev-page" type="button" class="button ghost" aria-label="上一页">上一页</button>
            <span id="page-label">第 1 / 1 页</span>
            <button id="next-page" type="button" class="button ghost" aria-label="下一页">下一页</button>
          </div>
        </section>
        <p class="status-line" id="status-line" role="status">正在载入本地片段语料…</p>
        <section class="fragment-list" id="fragment-list" aria-live="polite"></section>
      </main>
      <footer class="site-footer">
        <p>判定类别：可发布 / 需改写 / 退回重写。位置不适用只影响承载语境，不把整条片段退回。</p>
        <p>页面默认只渲染当前页 24 条；逐条全量节点与三处承载矩阵可通过页面调试接口或导出 JSON 核对。</p>
      </footer>
    `;
    return shell;
  }

  await loadProfile(initialScale, 'canonical');
}
