import './styles.css';
import { adjudicateFragment } from './core/security.js';
import { createFragmentCard, categoryLabel, carrierLabel } from './core/dom-renderer.js';
import { inspectElement, collectExternalAndScriptEvidence, findFragmentContent } from './core/dom-inspect.js';
import { renderSerializedNode } from './core/dom-renderer.js';
import { percentile, stableFingerprint } from './core/location.js';
import type {
  AdjudicationResult,
  CaptionFragment,
  Carrier,
  CorpusFile,
  IssueCategory,
  Scale,
  SerializedNode,
  Verdict,
} from './core/types.js';

type OrderMode = 'canonical' | 'reverse' | 'shuffle';
type VerdictFilter = Verdict | 'all';

interface DeskState {
  profile: Scale;
  fragmentsById: Map<string, CaptionFragment>;
  results: Map<string, AdjudicationResult>;
  durations: number[];
  order: string[];
  orderMode: OrderMode;
  verdictFilter: VerdictFilter;
  query: string;
  zoneOrder: Carrier[];
  readyAtMs: number | null;
  paintedAtMs: number | null;
  domMismatchCount: number;
}

export interface CaptionDeskSnapshot {
  profile: Scale;
  total: number;
  counts: Record<Verdict, number>;
  categoryCounts: Record<IssueCategory, number>;
  orderMode: OrderMode;
  readyAtMs: number | null;
  paintedAtMs: number | null;
  p95AdjudicationMs: number;
  maxAdjudicationMs: number;
  fingerprint: string;
  domMismatchCount: number;
  security: ReturnType<typeof collectExternalAndScriptEvidence>;
  visibleCards: number;
}

export interface CaptionDeskApi {
  snapshot: () => CaptionDeskSnapshot;
  getFragmentTree: (id: string) => SerializedNode | null;
  getAdjudication: (id: string) => AdjudicationResult | null;
  getVerdictMap: () => Record<string, { verdict: Verdict; fingerprint: string; categories: IssueCategory[] }>;
  loadProfile: (profile: Scale, orderMode?: OrderMode) => Promise<CaptionDeskSnapshot>;
  loadBatch: (batch: CorpusFile | CaptionFragment[], orderMode?: OrderMode) => CaptionDeskSnapshot;
  runCarrierMatrix: (ids?: string[]) => { tested: number; mismatches: Array<{ id: string; carrier: Carrier }> };
  applyFilters: (filters: { verdict?: VerdictFilter; query?: string }) => void;
}

declare global {
  interface Window {
    __CAPTION_DESK__?: CaptionDeskApi;
  }
}

const ZONE_DEFINITIONS: Array<{ carrier: Carrier; title: string; description: string; slots: Carrier[] }> = [
  {
    carrier: 'body',
    title: '正文说明区',
    description: '合作机构回填的图版正文、段落与数学后随文。',
    slots: ['body'],
  },
  {
    carrier: 'formula',
    title: '公式记号区',
    description: '受控数学记号渲染为 MathML 公式根，闭合边界后的文字留在公式外。',
    slots: ['formula'],
  },
  {
    carrier: 'figure',
    title: '图版与图例位',
    description: '站内图版链接、受控 SVG 命名空间标记与图例说明。',
    slots: ['figure', 'legend'],
  },
  {
    carrier: 'inline',
    title: '行内补充说明位',
    description: '行内公式、补充标记和站内引用的同一归属管线。',
    slots: ['inline'],
  },
];

function createElement<K extends keyof HTMLElementTagNameMap>(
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

function orderIds(fragments: CaptionFragment[], mode: OrderMode): string[] {
  const ids = fragments.map((fragment) => fragment.id);
  if (mode === 'canonical') return ids;
  if (mode === 'reverse') return [...ids].reverse();
  const random = mulberry32(20261211 + fragments.length * 7919);
  const shuffled = [...ids];
  for (let index = shuffled.length - 1; index > 0; index -= 1) {
    const swapIndex = Math.floor(random() * (index + 1));
    [shuffled[index], shuffled[swapIndex]] = [shuffled[swapIndex], shuffled[index]];
  }
  return shuffled;
}

function canonicalJson(value: SerializedNode): string {
  return JSON.stringify(value);
}

function isCorpusFile(value: CorpusFile | CaptionFragment[]): value is CorpusFile {
  return !Array.isArray(value) && Array.isArray(value.fragments);
}

export async function mountDesk(root: HTMLElement): Promise<void> {
  const initialProfile = new URLSearchParams(window.location.search).get('scale') === 'triple' ? 'triple' : 'base';
  const state: DeskState = {
    profile: initialProfile,
    fragmentsById: new Map(),
    results: new Map(),
    durations: [],
    order: [],
    orderMode: 'canonical',
    verdictFilter: 'all',
    query: '',
    zoneOrder: ['body', 'formula', 'figure', 'inline'],
    readyAtMs: null,
    paintedAtMs: null,
    domMismatchCount: 0,
  };

  root.innerHTML = '';
  root.appendChild(buildShell());
  const zonesContainer = root.querySelector<HTMLDivElement>('#zones')!;
  const ledgerBody = root.querySelector<HTMLTableSectionElement>('#ledger-body')!;
  const summaryContainer = root.querySelector<HTMLDivElement>('#summary-cards')!;
  const statusLine = root.querySelector<HTMLParagraphElement>('#status-line')!;
  const scaleSelect = root.querySelector<HTMLSelectElement>('#scale-select')!;
  const orderSelect = root.querySelector<HTMLSelectElement>('#order-select')!;
  const searchInput = root.querySelector<HTMLInputElement>('#search-input')!;
  const filterBar = root.querySelector<HTMLDivElement>('#verdict-filters')!;
  const zoneOrderSelect = root.querySelector<HTMLSelectElement>('#zone-order-select')!;
  const exportButton = root.querySelector<HTMLButtonElement>('#export-button')!;
  const reloadButton = root.querySelector<HTMLButtonElement>('#reload-button')!;

  scaleSelect.value = initialProfile;

  filterBar.addEventListener('click', (event) => {
    const button = (event.target as HTMLElement).closest<HTMLButtonElement>('[data-verdict-filter]');
    if (!button) return;
    state.verdictFilter = button.dataset.verdictFilter as VerdictFilter;
    updateFilterButtons();
    applyFilters();
  });
  searchInput.addEventListener('input', () => {
    state.query = searchInput.value.trim().toLowerCase();
    applyFilters();
  });
  scaleSelect.addEventListener('change', () => {
    const profile = scaleSelect.value as Scale;
    window.history.replaceState(null, '', `/?scale=${profile}`);
    void loadProfile(profile, state.orderMode);
  });
  orderSelect.addEventListener('change', () => {
    state.orderMode = orderSelect.value as OrderMode;
    if (state.fragmentsById.size > 0) void loadBatch([...state.fragmentsById.values()], state.orderMode);
  });
  zoneOrderSelect.addEventListener('change', () => {
    state.zoneOrder = zoneOrderSelect.value === 'reverse'
      ? ['inline', 'figure', 'formula', 'body']
      : ['body', 'formula', 'figure', 'inline'];
    applyZoneOrder();
  });
  exportButton.addEventListener('click', () => exportReport());
  reloadButton.addEventListener('click', () => void loadProfile(state.profile, state.orderMode));

  const api: CaptionDeskApi = {
    snapshot: () => buildSnapshot(),
    getFragmentTree: (id) => {
      const content = findFragmentContent(document, id);
      return content ? inspectElement(content) : null;
    },
    getAdjudication: (id) => state.results.get(id) ?? null,
    getVerdictMap: () => {
      const map: Record<string, { verdict: Verdict; fingerprint: string; categories: IssueCategory[] }> = {};
      for (const [id, result] of state.results) {
        map[id] = {
          verdict: result.verdict,
          fingerprint: result.fingerprint,
          categories: [...new Set(result.issues.map((issue) => issue.category))],
        };
      }
      return map;
    },
    loadProfile: async (profile, orderMode = 'canonical') => loadProfile(profile, orderMode),
    loadBatch: (batch, orderMode = 'canonical') => loadBatch(batch, orderMode),
    runCarrierMatrix: (ids) => runCarrierMatrix(ids),
    applyFilters: (filters) => {
      if (filters.verdict) state.verdictFilter = filters.verdict;
      if (filters.query !== undefined) {
        state.query = filters.query.trim().toLowerCase();
        searchInput.value = filters.query;
      }
      updateFilterButtons();
      applyFilters();
    },
  };
  window.__CAPTION_DESK__ = api;

  async function loadProfile(profile: Scale, orderMode: OrderMode): Promise<CaptionDeskSnapshot> {
    statusLine.textContent = `正在载入 ${profile === 'base' ? '200 条基准档' : '600 条三倍档'} 本地片段…`;
    const response = await fetch(`/data/fragments-${profile}.json`, { cache: 'no-store' });
    if (!response.ok) throw new Error(`片段数据加载失败：HTTP ${response.status}`);
    const corpus = (await response.json()) as CorpusFile;
    return loadBatch(corpus, orderMode);
  }

  function loadBatch(batch: CorpusFile | CaptionFragment[], orderMode: OrderMode): CaptionDeskSnapshot {
    const corpus = isCorpusFile(batch) ? batch : {
      profile: state.profile,
      generatedAt: '',
      baselineCommit: '',
      recordId: '',
      count: batch.length,
      fragments: batch,
    };
    state.profile = corpus.profile;
    state.orderMode = orderMode;
    orderSelect.value = orderMode;
    scaleSelect.value = corpus.profile;
    const baselineElement = root.querySelector<HTMLElement>('#build-baseline');
    if (baselineElement) {
      baselineElement.textContent = `构建基线 ${corpus.baselineCommit || '未知'} · 反馈记录 ${corpus.recordId || '—'} · 当前批次 ${corpus.profile} · 产物关闭 source map`;
    }
    state.fragmentsById.clear();
    state.results.clear();
    state.durations = [];

    for (const fragment of corpus.fragments) {
      state.fragmentsById.set(fragment.id, fragment);
      const started = performance.now();
      const result = adjudicateFragment(fragment);
      state.durations.push(performance.now() - started);
      state.results.set(fragment.id, result);
    }
    state.order = orderIds(corpus.fragments, orderMode);

    renderZones();
    renderLedger();
    renderSummary();
    updateFilterButtons();
    applyFilters();
    verifyDomOwnership();
    state.readyAtMs = performance.now();
    document.documentElement.dataset.ready = 'true';
    statusLine.textContent = `已可交互 · ${corpus.count} 条片段已裁定并进入四个承载位；归属核对 ${state.domMismatchCount} 处不一致。`;
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        state.paintedAtMs = performance.now();
        document.documentElement.dataset.painted = 'true';
      });
    });
    return buildSnapshot();
  }

  function renderZones(): void {
    zonesContainer.innerHTML = '';
    const zoneElements = new Map<Carrier, HTMLElement>();
    for (const definition of ZONE_DEFINITIONS) {
      const section = createElement('section', `zone zone-${definition.carrier}`);
      section.dataset.zone = definition.carrier;
      const header = createElement('header', 'zone-header');
      const heading = createElement('h2', undefined, definition.title);
      const description = createElement('p', 'zone-description', definition.description);
      const count = createElement('span', 'zone-count', '0 条');
      header.append(heading, description, count);
      const slots = createElement('div', 'zone-slots');
      for (const slotCarrier of definition.slots) {
        const slot = createElement('div', `fragment-slot slot-${slotCarrier}`);
        slot.dataset.carrier = slotCarrier;
        if (definition.slots.length > 1) {
          const slotLabel = createElement('h3', 'slot-label', slotCarrier === 'figure' ? '图版位' : '图例位');
          slot.appendChild(slotLabel);
        }
        slots.appendChild(slot);
      }
      section.append(header, slots);
      zoneElements.set(definition.carrier, section);
      zonesContainer.appendChild(section);
    }

    for (const id of state.order) {
      const fragment = state.fragmentsById.get(id);
      const result = state.results.get(id);
      if (!fragment || !result) continue;
      const card = createFragmentCard(fragment, result);
      const zoneDefinition = ZONE_DEFINITIONS.find((zone) => zone.slots.includes(fragment.carrier));
      const zoneElement = zoneDefinition ? zoneElements.get(zoneDefinition.carrier) : undefined;
      const slot = zoneElement?.querySelector<HTMLElement>(`.fragment-slot[data-carrier="${fragment.carrier}"]`)
        ?? zoneElement?.querySelector<HTMLElement>('.fragment-slot');
      (slot ?? zonesContainer).appendChild(card);
    }
    applyZoneOrder();
    for (const definition of ZONE_DEFINITIONS) {
      const section = zoneElements.get(definition.carrier);
      const count = section?.querySelector<HTMLSpanElement>('.zone-count');
      const cards = section?.querySelectorAll<HTMLElement>('.fragment-card').length ?? 0;
      if (count) count.textContent = `${cards} 条`;
    }
  }

  function applyZoneOrder(): void {
    for (const carrier of state.zoneOrder) {
      const section = zonesContainer.querySelector<HTMLElement>(`[data-zone="${carrier}"]`);
      if (section) zonesContainer.appendChild(section);
    }
  }

  function renderLedger(): void {
    ledgerBody.innerHTML = '';
    const fragmentById = state.fragmentsById;
    for (const id of state.order) {
      const fragment = fragmentById.get(id);
      const result = state.results.get(id);
      if (!fragment || !result) continue;
      const row = createElement('tr', `ledger-row verdict-row-${result.verdict}`);
      row.dataset.fragmentId = id;
      const categories = [...new Set(result.issues.map((issue) => issue.category))];
      const firstLocation = result.issues[0]?.location;
      row.innerHTML = `
        <td class="ledger-id"></td>
        <td class="ledger-carrier"></td>
        <td><span class="verdict-badge verdict-badge-${result.verdict}"></span></td>
        <td class="ledger-categories"></td>
        <td class="ledger-location"></td>
        <td class="ledger-fingerprint"></td>
      `;
      row.querySelector('.ledger-id')!.textContent = id;
      row.querySelector('.ledger-carrier')!.textContent = carrierLabel(fragment.carrier);
      row.querySelector('.verdict-badge')!.textContent = result.verdict === 'public' ? '公开' : result.verdict === 'rewrite' ? '改写后公开' : '退回';
      row.querySelector('.ledger-categories')!.textContent = categories.length ? categories.map(categoryLabel).join('；') : '无';
      row.querySelector('.ledger-location')!.textContent = firstLocation
        ? `${firstLocation.line}:${firstLocation.column} ${firstLocation.token}`
        : '—';
      row.querySelector('.ledger-fingerprint')!.textContent = result.fingerprint.slice(0, 8);
      row.addEventListener('click', () => focusFragment(id));
      ledgerBody.appendChild(row);
    }
  }

  function renderSummary(): void {
    const counts: Record<Verdict, number> = { public: 0, rewrite: 0, reject: 0 };
    const categoryCounts: Record<IssueCategory, number> = {
      'math-nested-markup': 0,
      'foreign-namespace-element': 0,
      'event-attribute': 0,
      'link-writing': 0,
    };
    for (const result of state.results.values()) {
      counts[result.verdict] += 1;
      for (const issue of result.issues) categoryCounts[issue.category] += 1;
    }
    const cards: Array<{ label: string; value: number; className: string; hint: string }> = [
      { label: '片段总数', value: state.results.size, className: 'summary-total', hint: state.profile === 'base' ? '基准档' : '约三倍档' },
      { label: '公开', value: counts.public, className: 'summary-public', hint: '直接进入公开正文' },
      { label: '改写后公开', value: counts.rewrite, className: 'summary-rewrite', hint: '按定位修正后可公开' },
      { label: '退回', value: counts.reject, className: 'summary-reject', hint: '高风险活动/外联写法' },
      { label: '数学嵌套', value: categoryCounts['math-nested-markup'], className: 'summary-math', hint: '问题实例数' },
      { label: '外来命名空间', value: categoryCounts['foreign-namespace-element'], className: 'summary-foreign', hint: '问题实例数' },
      { label: '事件/脚本', value: categoryCounts['event-attribute'], className: 'summary-event', hint: '问题实例数' },
      { label: '链接写法', value: categoryCounts['link-writing'], className: 'summary-link', hint: '问题实例数' },
    ];
    summaryContainer.innerHTML = '';
    for (const card of cards) {
      const item = createElement('div', `summary-card ${card.className}`);
      const value = createElement('strong', 'summary-value', String(card.value));
      const label = createElement('span', 'summary-label', card.label);
      const hint = createElement('small', 'summary-hint', card.hint);
      item.append(value, label, hint);
      summaryContainer.appendChild(item);
    }
  }

  function updateFilterButtons(): void {
    filterBar.querySelectorAll<HTMLButtonElement>('[data-verdict-filter]').forEach((button) => {
      button.classList.toggle('active', button.dataset.verdictFilter === state.verdictFilter);
    });
  }

  function fragmentMatches(fragment: CaptionFragment, result: AdjudicationResult): boolean {
    if (state.verdictFilter !== 'all' && result.verdict !== state.verdictFilter) return false;
    if (!state.query) return true;
    const haystack = `${fragment.id} ${fragment.partner} ${fragment.figureNo} ${fragment.text} ${result.issues.map((issue) => `${issue.message} ${issue.code} ${issue.location.token}`).join(' ')}`.toLowerCase();
    return haystack.includes(state.query);
  }

  function applyFilters(): void {
    let visible = 0;
    for (const [id, fragment] of state.fragmentsById) {
      const result = state.results.get(id);
      const card = document.querySelector<HTMLElement>(`.fragment-card[data-fragment-id="${cssEscape(id)}"]`);
      const row = ledgerBody.querySelector<HTMLTableRowElement>(`tr[data-fragment-id="${cssEscape(id)}"]`);
      const matches = result ? fragmentMatches(fragment, result) : false;
      if (card) card.hidden = !matches;
      if (row) row.hidden = !matches;
      if (matches) visible += 1;
    }
    statusLine.textContent = `显示 ${visible} / ${state.results.size} 条；全量片段仍保留在四个承载位与台账中，筛选只改变可见性。`;
  }

  function focusFragment(id: string): void {
    const card = document.querySelector<HTMLElement>(`.fragment-card[data-fragment-id="${cssEscape(id)}"]`);
    if (!card) return;
    card.hidden = false;
    card.scrollIntoView({ behavior: 'smooth', block: 'center' });
    card.classList.add('highlight');
    window.setTimeout(() => card.classList.remove('highlight'), 1600);
  }

  function verifyDomOwnership(): void {
    let mismatches = 0;
    for (const [id, result] of state.results) {
      const content = findFragmentContent(document, id);
      if (!content) {
        mismatches += 1;
        continue;
      }
      const actual = inspectElement(content);
      if (canonicalJson(actual) !== canonicalJson(result.document.root)) mismatches += 1;
    }
    state.domMismatchCount = mismatches;
  }

  function buildSnapshot(): CaptionDeskSnapshot {
    const counts: Record<Verdict, number> = { public: 0, rewrite: 0, reject: 0 };
    const categoryCounts: Record<IssueCategory, number> = {
      'math-nested-markup': 0,
      'foreign-namespace-element': 0,
      'event-attribute': 0,
      'link-writing': 0,
    };
    for (const result of state.results.values()) {
      counts[result.verdict] += 1;
      for (const issue of result.issues) categoryCounts[issue.category] += 1;
    }
    const sortedDurations = [...state.durations].sort((left, right) => left - right);
    const visibleCards = Array.from(document.querySelectorAll<HTMLElement>('.fragment-card')).filter((card) => !card.hidden).length;
    return {
      profile: state.profile,
      total: state.results.size,
      counts,
      categoryCounts,
      orderMode: state.orderMode,
      readyAtMs: state.readyAtMs,
      paintedAtMs: state.paintedAtMs,
      p95AdjudicationMs: Number(percentile(sortedDurations, 0.95).toFixed(4)),
      maxAdjudicationMs: Number((sortedDurations.at(-1) ?? 0).toFixed(4)),
      fingerprint: stableFingerprint([...state.results.keys()].sort().map((id) => state.results.get(id)?.fingerprint ?? '').join('|')),
      domMismatchCount: state.domMismatchCount,
      security: collectExternalAndScriptEvidence(zonesContainer, window.location.origin),
      visibleCards,
    };
  }

  function runCarrierMatrix(ids?: string[]): { tested: number; mismatches: Array<{ id: string; carrier: Carrier }> } {
    const selected = ids ?? [...state.results.keys()];
    const carriers: Carrier[] = ['body', 'formula', 'figure', 'legend', 'inline'];
    const mismatches: Array<{ id: string; carrier: Carrier }> = [];
    for (const id of selected) {
      const result = state.results.get(id);
      if (!result) continue;
      for (const carrier of carriers) {
        const host = document.createElement('div');
        host.dataset.carrier = carrier;
        host.className = 'carrier-probe';
        host.appendChild(renderSerializedNode(result.document.root));
        const renderedRoot = host.firstElementChild;
        if (!renderedRoot) {
          mismatches.push({ id, carrier });
          continue;
        }
        const actual = inspectElement(renderedRoot);
        if (canonicalJson(actual) !== canonicalJson(result.document.root)) mismatches.push({ id, carrier });
      }
    }
    return { tested: selected.length * carriers.length, mismatches };
  }

  function exportReport(): void {
    const report = {
      exportedAt: new Date().toISOString(),
      profile: state.profile,
      snapshot: buildSnapshot(),
      adjudications: [...state.results.values()],
    };
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `caption-adjudication-${state.profile}.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  }

  function buildShell(): HTMLElement {
    const shell = createElement('div', 'app-shell');
    shell.dataset.ready = 'false';
    shell.dataset.painted = 'false';
    shell.innerHTML = `
      <header class="site-header">
        <div class="header-inner">
          <div class="title-block">
            <p class="eyebrow">科研成果公开页 · 图版说明基线 ${state.profile === 'base' ? '200' : '600'}</p>
            <h1>成果图版说明归属与准入裁定台</h1>
            <p class="subtitle">同一构建产物内核对正文、公式、图版/图例与行内补充位的真实 DOM 归属、安全边界和裁定依据。</p>
          </div>
          <div class="header-controls">
            <label class="control">语料规模
              <select id="scale-select" aria-label="语料规模">
                <option value="base">基准档 200 条</option>
                <option value="triple">三倍档 600 条</option>
              </select>
            </label>
            <label class="control">批序
              <select id="order-select" aria-label="片段批序">
                <option value="canonical">编号顺序</option>
                <option value="reverse">逆序</option>
                <option value="shuffle">确定性乱序</option>
              </select>
            </label>
            <label class="control">承载位序
              <select id="zone-order-select" aria-label="承载位顺序">
                <option value="standard">标准四区</option>
                <option value="reverse">倒序四区</option>
              </select>
            </label>
            <button id="reload-button" type="button" class="button secondary">重新载入</button>
            <button id="export-button" type="button" class="button primary">导出裁定 JSON</button>
          </div>
        </div>
      </header>
      <main class="page-main">
        <section class="summary-section" aria-label="裁定汇总">
          <div id="summary-cards" class="summary-cards"></div>
          <p id="status-line" class="status-line" role="status">正在初始化本地工程…</p>
        </section>
        <section class="toolbar" aria-label="筛选与搜索">
          <div id="verdict-filters" class="verdict-filters">
            <button type="button" class="filter-button active" data-verdict-filter="all">全部</button>
            <button type="button" class="filter-button" data-verdict-filter="public">公开</button>
            <button type="button" class="filter-button" data-verdict-filter="rewrite">改写后公开</button>
            <button type="button" class="filter-button" data-verdict-filter="reject">退回</button>
          </div>
          <input id="search-input" class="search-input" type="search" placeholder="搜索编号、机构、图版号、类别或定位令牌" aria-label="搜索片段" />
        </section>
        <div id="zones" class="zones"></div>
        <section class="ledger-section" aria-label="本批裁定台账">
          <div class="section-heading">
            <h2>本批裁定台账</h2>
            <p>点击任意行可定位到对应承载卡片；每条改写/退回均含类别、行列、偏移和令牌。</p>
          </div>
          <div class="ledger-scroll">
            <table class="ledger-table">
              <thead>
                <tr><th>片段编号</th><th>承载位</th><th>裁定</th><th>可定位类别</th><th>首个位置</th><th>指纹</th></tr>
              </thead>
              <tbody id="ledger-body"></tbody>
            </table>
          </div>
        </section>
        <footer class="site-footer">
          <p>本地静态构建 · 无外部账号、无运行时第三方依赖 · 产物关闭 source map · CSP 禁止外部脚本与对象插件。</p>
          <p id="build-baseline" class="build-baseline">构建基线载入中…</p>
        </footer>
      </main>
    `;
    return shell;
  }

  await loadProfile(initialProfile, 'canonical');
}

function cssEscape(value: string): string {
  return typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(value) : value.replace(/["\\]/g, '\\$&');
}
