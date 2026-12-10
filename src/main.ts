import './styles.css';
import { catalog as bundledCatalog, materialOptions, specOptions } from './generated/catalog';
import {
  getCachedDetail,
  getCachedDetails,
  isLocallyCached,
  loadMaterial,
  precacheImages,
  type UpdateNotice,
} from './data-service';
import { Telemetry } from './telemetry';
import type {
  Filters,
  LoadOutcome,
  MaterialDetail,
  MaterialSummary,
  SourceState,
  TrustOverall,
} from './types';

const app = document.querySelector<HTMLDivElement>('#app');
if (!app) throw new Error('App root is missing');

const telemetry = new Telemetry();
const catalogRecords: MaterialSummary[] = bundledCatalog.map((item) => ({ ...item, specs: [...item.specs] }));
const summarySource = new Map<string, 'new' | 'reuse'>();
const cardState = new Map<string, 'ready' | 'updating' | 'missing'>();
const loadedImages = new Set<string>();
const preCachedImages = new Set<string>();
const imageSettled = new Map<string, SourceState>();

type TrustDecision = 'accept' | 'reject' | null;
type DetailAvailability = 'loading' | 'ready' | 'stale' | 'missing';

interface AppState {
  view: 'catalog' | 'detail';
  filters: Filters;
  detailId: string | null;
  detailOutcome: LoadOutcome | null;
  detailImageUrls: string[];
  detailImageStates: Map<string, SourceState>;
  detailAvailability: DetailAvailability;
  trustVerified: boolean;
  trustDecision: TrustDecision;
  catalogScroll: number;
  detailRequest: number;
}

const state: AppState = {
  view: 'catalog',
  filters: readFiltersFromLocation(),
  detailId: null,
  detailOutcome: null,
  detailImageUrls: [],
  detailImageStates: new Map(),
  detailAvailability: 'loading',
  trustVerified: false,
  trustDecision: null,
  catalogScroll: 0,
  detailRequest: 0,
};

for (const record of catalogRecords) summarySource.set(record.id, 'reuse');

function escapeHtml(value: unknown): string {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

function cloneFilters(filters: Filters): Filters {
  return { material: filters.material, spec: filters.spec };
}

function readStoredFilters(): Filters | null {
  try {
    const raw = sessionStorage.getItem('gsb-filters-v1');
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<Filters>;
    return validateFilters({
      material: String(parsed.material ?? 'all'),
      spec: String(parsed.spec ?? 'all'),
    });
  } catch {
    return null;
  }
}

function validateFilters(filters: Filters): Filters {
  const material = materialOptions.some((option) => option.value === filters.material) ? filters.material : 'all';
  const spec = specOptions.some((option) => option.value === filters.spec) ? filters.spec : 'all';
  return { material, spec };
}

function readFiltersFromLocation(): Filters {
  const params = new URLSearchParams(window.location.search);
  if (params.has('material') || params.has('spec')) {
    return validateFilters({
      material: params.get('material') ?? 'all',
      spec: params.get('spec') ?? 'all',
    });
  }
  return readStoredFilters() ?? { material: 'all', spec: 'all' };
}

function storeFilters(): void {
  try {
    sessionStorage.setItem('gsb-filters-v1', JSON.stringify(state.filters));
  } catch {
    // Storage can be unavailable in privacy modes; navigation still retains memory state.
  }
}

function catalogUrl(filters = state.filters): string {
  const params = new URLSearchParams();
  if (filters.material !== 'all') params.set('material', filters.material);
  if (filters.spec !== 'all') params.set('spec', filters.spec);
  const query = params.toString();
  return query ? `/?${query}` : '/';
}

function detailUrl(id: string): string {
  return `/materials/${encodeURIComponent(id)}`;
}

function filterChipMarkup(option: { value: string; label: string; count: number }, kind: 'material' | 'spec'): string {
  return `
    <button class="filter-chip" type="button" data-filter-${kind}="${escapeHtml(option.value)}" aria-label="${escapeHtml(option.label)}" aria-pressed="false">
      <span>${escapeHtml(option.label)}</span>
      <small data-count-for-${kind}="${escapeHtml(option.value)}">${option.count}</small>
    </button>`;
}

function catalogCardMarkup(item: MaterialSummary, index: number): string {
  const specText = item.specs.length > 1 ? `${item.specs[0]} · 另 ${item.specs.length - 1} 种` : item.specs[0];
  return `
    <a class="material-card" href="${detailUrl(item.id)}" data-material-id="${escapeHtml(item.id)}" data-resource-state="ready" aria-label="${escapeHtml(item.name)}，${escapeHtml(item.materialLabel)}，库存 ${item.stock} ${escapeHtml(item.unit)}">
      <div class="card-thumb">
        <img src="${escapeHtml(item.image)}" data-image-url="${escapeHtml(item.image)}" width="118" height="95" alt="${escapeHtml(item.name)}现场影像" loading="${index < 2 ? 'eager' : 'lazy'}" decoding="async" />
        <span class="card-badge" data-card-badge hidden></span>
      </div>
      <div class="card-content">
        <div class="card-heading">
          <h2 data-field="name">${escapeHtml(item.name)}</h2>
          <span class="material-tag">${escapeHtml(item.materialLabel)}</span>
        </div>
        <p class="card-spec" data-field="spec">${escapeHtml(specText)}</p>
        <div class="card-meta">
          <span><span class="stock-mark"></span><strong data-field="stock">${item.stock}</strong> <span data-field="unit">${escapeHtml(item.unit)}</span></span>
          <span data-field="location">${escapeHtml(item.location)}</span>
        </div>
        <div class="card-footer">
          <span>${escapeHtml(item.code)}</span>
          <span data-field="condition">${escapeHtml(item.condition)}</span>
        </div>
      </div>
    </a>`;
}

app.innerHTML = `
  <header class="appbar">
    <button class="icon-button" id="back-button" type="button" aria-label="返回目录" hidden>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 5-7 7 7 7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
    </button>
    <a class="brand" id="brand-link" href="/" aria-label="再材目录首页">
      <img class="brand-mark" src="/images/mark.svg" width="34" height="34" alt="" />
      <span class="brand-copy" id="brand-copy"><strong>再材</strong><small>REUSE MATERIALS</small></span>
    </a>
    <div class="route-title" id="route-title" hidden></div>
    <span class="appbar-spacer"></span>
    <span class="online-dot" id="connection-pill">现场目录</span>
  </header>

  <main class="view catalog-view" id="catalog-view">
    <section class="catalog-intro" aria-labelledby="catalog-title">
      <p class="eyebrow">现场选材 · 即时核验</p>
      <h1 id="catalog-title">可再利用<br />建筑材料目录</h1>
      <p>按材质和规格筛查存量。进入详情核对版本、规格与库存，返回后继续比较。</p>
    </section>

    <section class="filter-panel" aria-label="目录筛选">
      <div class="filter-heading">
        <h2>筛选可用材料</h2>
        <span class="result-count" id="result-count" data-testid="result-count">0 条</span>
      </div>
      <div class="filter-label-row"><span>材质</span><span>单选</span></div>
      <div class="chip-row" id="material-filters" role="group" aria-label="按材质筛选">
        ${materialOptions.map((option) => filterChipMarkup(option, 'material')).join('')}
      </div>
      <div class="filter-label-row"><span>规格</span><span>可横向滑动</span></div>
      <div class="chip-row" id="spec-filters" role="group" aria-label="按规格筛选">
        ${specOptions.map((option) => filterChipMarkup(option, 'spec')).join('')}
      </div>
      <div class="filter-foot">
        <p class="filter-summary" id="active-filter-summary"></p>
        <button class="text-button" id="reset-filters" type="button">清除筛选</button>
      </div>
      <div class="session-trust" id="catalog-trust-summary" data-testid="catalog-trust-summary">
        <span class="trust-pulse"></span>
        <span>已选 <strong data-catalog-visible>0</strong> 条 · 本地复用 <strong data-catalog-reuse>0</strong> · 本次新取 <strong data-catalog-new>0</strong> · 待核验 <strong data-catalog-pending>0</strong><span data-catalog-missing></span></span>
      </div>
    </section>

    <section class="catalog-list" id="catalog-list" aria-label="可再利用材料列表">
      ${catalogRecords.map(catalogCardMarkup).join('')}
    </section>

    <section class="empty-state" id="empty-state" aria-live="polite" hidden>
      <div>
        <div class="empty-icon">
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M3.5 8.5 12 3l8.5 5.5v7L12 21l-8.5-5.5v-7Z" stroke="currentColor" stroke-width="1.6"/><path d="M8 12.5h8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
        </div>
        <h2>没有匹配的材料</h2>
        <p>当前材质与规格组合为空。清除一个条件即可继续查看其他存量。</p>
        <button class="text-button" id="empty-reset" type="button">恢复全部材料</button>
      </div>
    </section>

    <p class="catalog-note">目录索引随构建发布；详情分块按需取得并校验版本。库存为现场盘点快照，最终以现场复核为准。</p>
  </main>

  <main class="view detail-view" id="detail-view" hidden></main>
  <div class="toast" id="toast" role="status" aria-live="polite"></div>
`;

const catalogView = required<HTMLElement>('#catalog-view');
const detailView = required<HTMLElement>('#detail-view');
const catalogList = required<HTMLElement>('#catalog-list');
const emptyState = required<HTMLElement>('#empty-state');
const resultCount = required<HTMLElement>('#result-count');
const activeFilterSummary = required<HTMLElement>('#active-filter-summary');
const catalogTrustSummary = required<HTMLElement>('#catalog-trust-summary');
const backButton = required<HTMLButtonElement>('#back-button');
const routeTitle = required<HTMLElement>('#route-title');
const brandCopy = required<HTMLElement>('#brand-copy');
const toast = required<HTMLElement>('#toast');

let toastTimer = 0;

function required<T extends Element>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (!element) throw new Error(`Missing element: ${selector}`);
  return element;
}

function getRecord(id: string): MaterialSummary | undefined {
  return catalogRecords.find((item) => item.id === id);
}

function getCard(id: string): HTMLAnchorElement | null {
  return catalogList.querySelector<HTMLAnchorElement>(`[data-material-id="${CSS.escape(id)}"]`);
}

function showToast(message: string): void {
  toast.textContent = message;
  toast.dataset.visible = 'true';
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.dataset.visible = 'false';
  }, 2800);
}

function visibleRecords(): MaterialSummary[] {
  return catalogRecords.filter(
    (item) =>
      (state.filters.material === 'all' || item.material === state.filters.material) &&
      (state.filters.spec === 'all' || item.specs.includes(state.filters.spec)),
  );
}

function updateFilterChipState(): void {
  document.querySelectorAll<HTMLButtonElement>('[data-filter-material]').forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.filterMaterial === state.filters.material));
  });
  document.querySelectorAll<HTMLButtonElement>('[data-filter-spec]').forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.filterSpec === state.filters.spec));
  });
}

function refreshFilterCounts(): void {
  for (const option of materialOptions) {
    const count = option.value === 'all'
      ? catalogRecords.length
      : catalogRecords.filter((item) => item.material === option.value).length;
    const label = document.querySelector<HTMLElement>(`[data-count-for-material="${CSS.escape(option.value)}"]`);
    if (label) label.textContent = String(count);
  }
  for (const option of specOptions) {
    if (option.value === 'all') continue;
    const count = catalogRecords.filter((item) => item.specs.includes(option.value)).length;
    const label = document.querySelector<HTMLElement>(`[data-count-for-spec="${CSS.escape(option.value)}"]`);
    if (label) label.textContent = String(count);
  }
  const allSpecCount = document.querySelector<HTMLElement>('[data-count-for-spec="all"]');
  if (allSpecCount) allSpecCount.textContent = String(catalogRecords.length);
}

function updateCatalogTrustSummary(): void {
  const visible = visibleRecords();
  let reuse = 0;
  let fresh = 0;
  let pending = 0;
  let missing = 0;
  for (const item of visible) {
    const availability = cardState.get(item.id) ?? 'ready';
    if (availability === 'missing') {
      missing += 1;
      continue;
    }
    if (availability === 'updating' || (state.view === 'detail' && state.detailId === item.id && state.detailAvailability === 'loading')) {
      pending += 1;
      continue;
    }
    const cache = getCachedDetail(item.id);
    if (!cache) continue;
    if (cache.source === 'new') fresh += 1;
    else reuse += 1;
  }
  const missingText = missing > 0 ? ` · 缺失 ${missing}` : '';
  const setSummaryValue = (selector: string, value: string): void => {
    const node = catalogTrustSummary.querySelector<HTMLElement>(selector);
    if (node) node.textContent = value;
  };
  setSummaryValue('[data-catalog-visible]', String(visible.length));
  setSummaryValue('[data-catalog-reuse]', String(reuse));
  setSummaryValue('[data-catalog-new]', String(fresh));
  setSummaryValue('[data-catalog-pending]', String(pending + missing));
  setSummaryValue('[data-catalog-missing]', missingText);
  catalogTrustSummary.setAttribute(
    'aria-label',
    `已选 ${visible.length} 条，本地复用 ${reuse}，本次新取得 ${fresh}，待核验或缺失 ${pending + missing}`,
  );
}

function applyFilters(options: { syncUrl?: boolean; preserveScroll?: boolean } = {}): void {
  const visible = new Set(visibleRecords().map((item) => item.id));
  for (const card of catalogList.querySelectorAll<HTMLAnchorElement>('.material-card')) {
    card.hidden = !visible.has(card.dataset.materialId ?? '');
  }
  catalogList.hidden = visible.size === 0;
  emptyState.hidden = visible.size !== 0;
  resultCount.textContent = `${visible.size} 条`;
  const labels: string[] = [];
  if (state.filters.material !== 'all') {
    labels.push(materialOptions.find((option) => option.value === state.filters.material)?.label ?? state.filters.material);
  }
  if (state.filters.spec !== 'all') labels.push(state.filters.spec);
  activeFilterSummary.textContent = labels.length ? `当前：${labels.join(" · ")}` : "当前：全部材质与规格";
  updateFilterChipState();
  updateCatalogTrustSummary();
  storeFilters();
  if (options.syncUrl && state.view === 'catalog') syncCatalogHistory();
  if (options.preserveScroll && state.view === 'catalog') {
    const y = state.catalogScroll;
    requestAnimationFrame(() => window.scrollTo({ top: y, behavior: 'auto' }));
  }
}

function syncCatalogHistory(): void {
  if (state.view !== 'catalog') return;
  state.catalogScroll = window.scrollY;
  const nextState = {
    gsb: true,
    view: 'catalog',
    filters: cloneFilters(state.filters),
    scrollY: state.catalogScroll,
  };
  try {
    history.replaceState(nextState, '', catalogUrl());
  } catch {
    // URL updates can fail in opaque origins; the in-memory state remains authoritative.
  }
}

function setFilter(next: Partial<Filters>): void {
  state.filters = validateFilters({ ...state.filters, ...next });
  state.catalogScroll = Math.min(window.scrollY, document.documentElement.scrollHeight);
  applyFilters({ syncUrl: true });
}

function attachImageTracking(img: HTMLImageElement): void {
  const url = img.dataset.imageUrl;
  if (!url) return;
  const onLoad = (): void => {
    const alreadyLoaded = loadedImages.has(url);
    const wasCached = preCachedImages.has(url);
    loadedImages.add(url);
    imageSettled.set(url, alreadyLoaded || wasCached ? 'reuse' : 'new');
    if (state.view === 'detail' && state.detailImageUrls.includes(url)) updateTrustPanel();
  };
  const onError = (): void => {
    imageSettled.set(url, 'error');
    if (state.view === 'detail' && state.detailImageUrls.includes(url)) updateTrustPanel();
  };
  img.addEventListener('load', onLoad);
  img.addEventListener('error', onError);
  if (img.complete && img.naturalWidth > 0) queueMicrotask(onLoad);
}

function bindCatalogImages(): void {
  catalogList.querySelectorAll<HTMLImageElement>('img[data-image-url]').forEach(attachImageTracking);
}

function setCardAvailability(id: string, availability: 'ready' | 'updating' | 'missing'): void {
  cardState.set(id, availability);
  const card = getCard(id);
  const record = getRecord(id);
  if (!card || !record) return;
  card.dataset.resourceState = availability;
  const badge = card.querySelector<HTMLElement>('[data-card-badge]');
  if (badge) {
    badge.hidden = availability === 'ready';
    badge.dataset.kind = availability === 'missing' ? 'warning' : 'updating';
    badge.textContent = availability === 'missing' ? '详情资料缺失' : '正在更新';
  }
  const stock = card.querySelector<HTMLElement>('[data-field="stock"]');
  const spec = card.querySelector<HTMLElement>('[data-field="spec"]');
  if (availability === 'missing') {
    if (stock) stock.textContent = '—';
    if (spec) spec.textContent = '规格待核验';
  } else {
    renderCardRecord(record);
  }
  updateCatalogTrustSummary();
}

function cardSpecText(item: MaterialSummary): string {
  return item.specs.length > 1 ? `${item.specs[0]} · 另 ${item.specs.length - 1} 种` : item.specs[0];
}

function renderCardRecord(item: MaterialSummary): void {
  const card = getCard(item.id);
  if (!card) return;
  const setText = (field: string, value: string): void => {
    const element = card.querySelector<HTMLElement>(`[data-field="${field}"]`);
    if (element) element.textContent = value;
  };
  setText('name', item.name);
  setText('spec', cardSpecText(item));
  setText('stock', String(item.stock));
  setText('unit', item.unit);
  setText('location', item.location);
  setText('condition', item.condition);
  const image = card.querySelector<HTMLImageElement>('img[data-image-url]');
  if (image && image.dataset.imageUrl !== item.image) {
    image.dataset.imageUrl = item.image;
    image.src = item.image;
  }
}

function updateCatalogRecord(detail: MaterialDetail): void {
  const index = catalogRecords.findIndex((item) => item.id === detail.id);
  if (index < 0) return;
  const previous = catalogRecords[index];
  const contentChanged =
    previous.name !== detail.name ||
    previous.material !== detail.material ||
    previous.stock !== detail.stock ||
    previous.location !== detail.location ||
    previous.condition !== detail.condition ||
    previous.specs.join('|') !== detail.specs.join('|');
  const next: MaterialSummary = {
    ...previous,
    code: detail.code,
    name: detail.name,
    material: detail.material,
    materialLabel: detail.materialLabel,
    specs: [...detail.specs],
    primarySpec: detail.primarySpec,
    dimensions: detail.dimensions,
    stock: detail.stock,
    unit: detail.unit,
    location: detail.location,
    condition: detail.condition,
    image: detail.image,
    images: [...detail.images],
    inspectedAt: detail.inspectedAt,
    revision: detail.revision,
  };
  catalogRecords[index] = next;
  summarySource.set(detail.id, contentChanged ? 'new' : 'reuse');
  renderCardRecord(next);
  refreshFilterCounts();
  const filtersStillMatch =
    (state.filters.material === 'all' || next.material === state.filters.material) &&
    (state.filters.spec === 'all' || next.specs.includes(state.filters.spec));
  if (!filtersStillMatch && state.view === 'catalog') {
    applyFilters({ syncUrl: false, preserveScroll: true });
  } else {
    updateCatalogTrustSummary();
  }
}

function trustLabel(source: SourceState): string {
  switch (source) {
    case 'new':
      return '本次新取得';
    case 'reuse':
      return '本地复用';
    case 'pending':
      return '尚未就绪';
    case 'stale':
      return '可能已过期';
    case 'missing':
      return '资料缺失';
    case 'error':
      return '获取失败';
  }
}

function aggregateImageState(): SourceState {
  if (state.detailImageUrls.length === 0) return 'pending';
  const statuses = state.detailImageUrls.map((url) => state.detailImageStates.get(url) ?? imageSettled.get(url) ?? 'pending');
  if (statuses.some((status) => status === 'error' || status === 'missing')) return 'error';
  if (statuses.some((status) => status === 'pending')) return 'pending';
  if (statuses.some((status) => status === 'new')) return 'new';
  return 'reuse';
}

function trustIcon(overall: TrustOverall): string {
  if (overall === 'pending' || overall === 'unverified') {
    return '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M12 7.5v5l3 2" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
  }
  if (overall === 'stale' || overall === 'missing') {
    return '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.8 21 20H3L12 3.8Z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M12 9v5M12 17.2v.2" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>';
  }
  return '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12.5 4.2 4.2L19 6.8" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/></svg>';
}

function updateTrustPanel(): void {
  if (state.view !== 'detail') return;
  const detailId = state.detailId;
  if (!detailId) return;
  const record = getRecord(detailId);
  const panel = detailView.querySelector<HTMLElement>('[data-trust-panel]');
  if (!record || !panel) return;

  const outcome = state.detailOutcome;
  const indexState = summarySource.get(detailId) ?? 'reuse';
  const chunkState: SourceState = outcome?.chunkState ?? 'pending';
  const imagesState = aggregateImageState();
  let overall: TrustOverall;
  let title: string;
  let description: string;
  let verified = false;

  if (chunkState === 'stale') {
    overall = 'stale';
    title = '资料可能已过期';
    description = '检测到当前材料有新版本，但新分块暂未取得。旧规格与旧库存已停用，不会作为当前值展示。';
  } else if (chunkState === 'missing' || chunkState === 'error') {
    overall = 'missing';
    title = '资料暂不可用';
    description = '该材料的路由分块未能取得，已显示可辨识的缺省占位；目录其他材料仍可筛选和比较。';
  } else if (outcome?.entry && outcome.verified) {
    verified = true;
    if (chunkState === 'new') {
      overall = 'verified-new';
      title = '本次新取得 · 已核验';
      description = '已取得服务端当前版本，以下规格与库存对应本次查阅；是否采信由你现场确认。';
    } else {
      overall = 'verified-reuse';
      title = '本地复用 · 已核验';
      description = '分块版本与当前服务端一致，图片来自本地复用；以下内容可直接与现场复核。';
    }
  } else if (outcome?.entry && !outcome.verified) {
    overall = 'unverified';
    title = '本地复用 · 未能核验';
    description = '版本端点暂不可达，当前内容来自本地缓存，可能不是最新版本；核验前不可直接采信。';
  } else {
    overall = 'pending';
    title = '正在核验本次资料';
    description = '正在读取路由分块和图片；未完成字段不会用旧内容代替，请稍候。';
  }

  if ((imagesState === 'pending' || imagesState === 'error') && overall.startsWith('verified')) {
    overall = 'pending';
    title = '资料已核验 · 图片尚未就绪';
    description = '规格与库存分块已核验，现场图片仍在读取。图片完成前本次查阅不能被标记为采信。';
    verified = false;
  }

  panel.dataset.state = overall;
  const titleElement = panel.querySelector<HTMLElement>('[data-trust-title]');
  const descriptionElement = panel.querySelector<HTMLElement>('[data-trust-description]');
  const orb = panel.querySelector<HTMLElement>('[data-trust-orb]');
  if (titleElement) titleElement.textContent = title;
  if (descriptionElement) descriptionElement.textContent = description;
  if (orb) {
    const icon = trustIcon(overall);
    if (orb.dataset.icon !== overall) {
      orb.innerHTML = icon;
      orb.dataset.icon = overall;
    }
  }
  panel.setAttribute('data-verified', String(verified));

  const revisions: Record<string, { state: SourceState; detail: string }> = {
    index: {
      state: indexState,
      detail: `索引 ${record.revision.slice(0, 8)}`,
    },
    chunk: {
      state: chunkState,
      detail: outcome?.entry
        ? `版本 ${outcome.entry.revision.slice(0, 8)}`
        : outcome?.error
          ? '未取得分块'
          : '读取中',
    },
    image: {
      state: imagesState,
      detail:
        imagesState === 'reuse'
          ? '共享影像缓存'
          : imagesState === 'new'
            ? '本次已取得'
            : imagesState === 'pending'
              ? '等待图片'
              : '图片未就绪',
    },
  };
  for (const [key, value] of Object.entries(revisions)) {
    const row = panel.querySelector<HTMLElement>(`[data-source-key="${key}"]`);
    const badge = row?.querySelector<HTMLElement>('.source-badge');
    const detail = row?.querySelector<HTMLElement>('.source-detail');
    if (badge) {
      badge.dataset.state = value.state;
      badge.textContent = trustLabel(value.state);
    }
    if (detail) detail.textContent = value.detail;
  }

  state.trustVerified = verified;
  if (!verified && state.trustDecision === 'accept') state.trustDecision = null;
  applyTrustDecision();
}

function applyTrustDecision(): void {
  if (state.view !== 'detail') return;
  const panel = detailView.querySelector<HTMLElement>('[data-trust-panel]');
  if (!panel) return;
  const accept = panel.querySelector<HTMLButtonElement>('[data-trust-decision="accept"]');
  const reject = panel.querySelector<HTMLButtonElement>('[data-trust-decision="reject"]');
  const note = panel.querySelector<HTMLElement>('[data-trust-decision-note]');
  if (accept) {
    accept.disabled = !state.trustVerified;
    accept.setAttribute('aria-pressed', String(state.trustDecision === 'accept'));
  }
  if (reject) reject.setAttribute('aria-pressed', String(state.trustDecision === 'reject'));
  if (note) {
    if (state.trustDecision === 'accept') {
      note.textContent = '已由你采信本次查阅。离开本条后，下次查阅需要重新确认。';
      note.dataset.decision = 'accept';
    } else if (state.trustDecision === 'reject') {
      note.textContent = '已标记为暂不采信。请重新获取资料或完成现场复核后再决定。';
      note.dataset.decision = 'reject';
    } else if (state.trustVerified) {
      note.textContent = '核验完成。请由现场使用者决定本次查阅是否可以采信。';
      note.dataset.decision = 'none';
    } else {
      note.textContent = '资料尚未完成核验，暂不能采信。';
      note.dataset.decision = 'none';
    }
  }
}

function detailShellMarkup(item: MaterialSummary): string {
  return `
    <section class="detail-header">
      <div class="detail-eyebrow">
        <span class="material-tag">${escapeHtml(item.materialLabel)}</span>
        <code>${escapeHtml(item.code)}</code>
      </div>
      <h1 data-detail-name data-testid="detail-name">${escapeHtml(item.name)}</h1>
      <p class="detail-location" data-detail-location>${escapeHtml(item.location)} · ${escapeHtml(item.condition)}</p>
    </section>

    <section class="trust-panel" data-state="pending" data-verified="false" data-trust-panel data-testid="trust-panel" aria-live="polite">
      <div class="trust-head">
        <div>
          <p class="eyebrow">查阅可信度</p>
          <h2 data-trust-title data-testid="trust-title">正在核验本次资料</h2>
        </div>
        <span class="trust-orb" data-trust-orb aria-hidden="true"></span>
      </div>
      <p class="trust-description" data-trust-description></p>
      <div class="trust-sources">
        <div class="trust-source" data-source-key="index">
          <span class="trust-source-name"><i class="source-glyph">索</i><span>目录索引</span><span class="source-detail"></span></span>
          <span class="source-badge" data-state="pending">尚未就绪</span>
        </div>
        <div class="trust-source" data-source-key="chunk">
          <span class="trust-source-name"><i class="source-glyph">块</i><span>材料资料</span><span class="source-detail"></span></span>
          <span class="source-badge" data-state="pending">尚未就绪</span>
        </div>
        <div class="trust-source" data-source-key="image">
          <span class="trust-source-name"><i class="source-glyph">图</i><span>现场图片</span><span class="source-detail"></span></span>
          <span class="source-badge" data-state="pending">尚未就绪</span>
        </div>
      </div>
      <div class="trust-actions">
        <button class="trust-action" type="button" data-trust-decision="accept" disabled>采信本次查阅</button>
        <button class="trust-action" type="button" data-trust-decision="reject">暂不采信</button>
      </div>
      <p class="trust-decision-note" data-trust-decision-note></p>
    </section>

    <figure class="detail-photo">
      <img src="${escapeHtml(item.image)}" data-image-url="${escapeHtml(item.image)}" width="720" height="450" alt="${escapeHtml(item.name)}现场影像" decoding="async" />
      <figcaption class="detail-photo-caption" data-image-caption>索引影像</figcaption>
    </figure>

    <section class="stock-panel" aria-label="库存">
      <div>
        <span class="stock-label">可用库存</span>
        <div class="stock-value">
          <strong data-detail-stock data-testid="detail-stock">—</strong>
          <span data-detail-unit></span>
        </div>
      </div>
      <div class="stock-side">
        <span class="stock-state" data-stock-state>核验中</span>
        <span class="stock-note" data-stock-note>正在读取最新库存</span>
      </div>
    </section>

    <section class="detail-section" aria-labelledby="spec-heading">
      <div class="section-heading">
        <h2 id="spec-heading">规格与批次</h2>
        <span data-spec-revision></span>
      </div>
      <dl class="spec-grid" data-spec-grid>
        <dt>主体规格</dt><dd data-testid="detail-spec">正在读取…</dd>
        <dt>单件尺寸</dt><dd>正在读取…</dd>
        <dt>外观等级</dt><dd>正在读取…</dd>
        <dt>存放位置</dt><dd>正在读取…</dd>
      </dl>
      <button class="detail-retry" type="button" data-retry hidden>重新取得该材料资料</button>
    </section>

    <section class="detail-section" aria-labelledby="description-heading">
      <div class="section-heading">
        <h2 id="description-heading">现场备注</h2>
        <span data-detail-updated></span>
      </div>
      <p class="detail-description" data-detail-description>正在核验资料，未完成的字段不会用旧值代替。</p>
      <div class="batch-line">
        <span>批次 <code data-detail-batch>—</code></span>
        <span>盘点 <span data-detail-inspected>—</span></span>
        <span data-detail-seller></span>
      </div>
    </section>

    <div class="detail-bottom-actions">
      <button class="primary-button" type="button" data-back-to-catalog>返回目录继续比较</button>
    </div>`;
}

function renderDetailShell(item: MaterialSummary): void {
  const existingId = detailView.dataset.detailMaterialId;
  if (!detailView.querySelector('[data-trust-panel]')) {
    detailView.innerHTML = detailShellMarkup(item);
    const hero = detailView.querySelector<HTMLImageElement>('img[data-image-url]');
    if (hero) attachImageTracking(hero);
  }
  detailView.dataset.detailMaterialId = item.id;
  const title = detailView.querySelector<HTMLElement>('[data-detail-name]');
  const location = detailView.querySelector<HTMLElement>('[data-detail-location]');
  if (title) title.textContent = item.name;
  if (location) location.textContent = `${item.location} · ${item.condition}`;
  if (existingId !== item.id) {
    const hero = detailView.querySelector<HTMLImageElement>('img[data-image-url]');
    if (hero && hero.dataset.imageUrl !== item.image) {
      hero.dataset.imageUrl = item.image;
      hero.src = item.image;
      attachImageTracking(hero);
    }
  }
  detailView.querySelectorAll<HTMLButtonElement>('[data-trust-decision]').forEach((button) => {
    button.setAttribute('aria-pressed', 'false');
  });
  const retry = detailView.querySelector<HTMLButtonElement>('[data-retry]');
  if (retry) retry.hidden = true;
  updateTrustPanel();
}

function setSpecGrid(rows: Array<{ label: string; value: string }>): void {
  const grid = detailView.querySelector<HTMLElement>('[data-spec-grid]');
  if (!grid) return;
  const definitions = [...grid.querySelectorAll('dt')];
  const values = [...grid.querySelectorAll('dd')];
  for (let index = 0; index < Math.min(definitions.length, rows.length); index += 1) {
    definitions[index].textContent = rows[index].label;
    values[index].textContent = rows[index].value;
  }
  for (let index = rows.length; index < definitions.length; index += 1) {
    definitions[index].textContent = '—';
    values[index].textContent = '—';
  }
}

function renderDetailData(detail: MaterialDetail): void {
  const title = detailView.querySelector<HTMLElement>('[data-detail-name]');
  const location = detailView.querySelector<HTMLElement>('[data-detail-location]');
  const stock = detailView.querySelector<HTMLElement>('[data-detail-stock]');
  const unit = detailView.querySelector<HTMLElement>('[data-detail-unit]');
  const stockState = detailView.querySelector<HTMLElement>('[data-stock-state]');
  const stockNote = detailView.querySelector<HTMLElement>('[data-stock-note]');
  const revision = detailView.querySelector<HTMLElement>('[data-spec-revision]');
  const updated = detailView.querySelector<HTMLElement>('[data-detail-updated]');
  const description = detailView.querySelector<HTMLElement>('[data-detail-description]');
  const batch = detailView.querySelector<HTMLElement>('[data-detail-batch]');
  const inspected = detailView.querySelector<HTMLElement>('[data-detail-inspected]');
  const seller = detailView.querySelector<HTMLElement>('[data-detail-seller]');
  const imageCaption = detailView.querySelector<HTMLElement>('[data-image-caption]');
  if (title) title.textContent = detail.name;
  if (location) location.textContent = `${detail.location} · ${detail.condition}`;
  if (stock) stock.textContent = String(detail.stock);
  if (unit) unit.textContent = detail.unit;
  if (stockState) stockState.textContent = '当前版本';
  if (stockNote) stockNote.textContent = detail.stockNote;
  if (revision) revision.textContent = `版本 ${detail.revision.slice(0, 8)}`;
  if (updated) updated.textContent = `更新 ${detail.updatedAt.slice(0, 10)}`;
  if (description) description.textContent = detail.description;
  if (batch) batch.textContent = detail.batch;
  if (inspected) inspected.textContent = detail.inspectedAt;
  if (seller) seller.textContent = detail.seller;
  if (imageCaption) imageCaption.textContent = '现场影像 · 按版本复用';
  setSpecGrid(detail.specRows);
  const retry = detailView.querySelector<HTMLButtonElement>('[data-retry]');
  if (retry) retry.hidden = true;

  const hero = detailView.querySelector<HTMLImageElement>('img[data-image-url]');
  if (hero && hero.dataset.imageUrl !== detail.image) {
    hero.dataset.imageUrl = detail.image;
    hero.src = detail.image;
    attachImageTracking(hero);
  }
  state.detailImageUrls = [detail.image];
  void resolveDetailImages();
  document.title = `${detail.name} · 再材`;
}

function renderDetailPlaceholder(message: string, stockStateText: string): void {
  const stock = detailView.querySelector<HTMLElement>('[data-detail-stock]');
  const stockState = detailView.querySelector<HTMLElement>('[data-stock-state]');
  const stockNote = detailView.querySelector<HTMLElement>('[data-stock-note]');
  const description = detailView.querySelector<HTMLElement>('[data-detail-description]');
  if (stock) stock.textContent = '—';
  if (stockState) stockState.textContent = stockStateText;
  if (stockNote) stockNote.textContent = message;
  if (description) description.textContent = message;
  setSpecGrid([
    { label: '主体规格', value: '待核验' },
    { label: '单件尺寸', value: '待核验' },
    { label: '外观等级', value: '待核验' },
    { label: '存放位置', value: '资料未就绪' },
  ]);
}

function renderDetailFailure(outcome: LoadOutcome): void {
  const record = state.detailId ? getRecord(state.detailId) : null;
  const message =
    outcome.chunkState === 'stale'
      ? '检测到新版本，但新资料暂未取得。旧规格已停用，请重试后再采信。'
      : '该材料的详情分块未能取得。这里是可辨识的缺省占位，不会用旧值伪造规格与库存。';
  renderDetailPlaceholder(message, outcome.chunkState === 'stale' ? '等待新版本' : '资料不可用');
  const retry = detailView.querySelector<HTMLButtonElement>('[data-retry]');
  if (retry) retry.hidden = false;
  if (record) {
    const caption = detailView.querySelector<HTMLElement>('[data-image-caption]');
    if (caption) caption.textContent = '索引影像 · 资料占位';
  }
  state.detailAvailability = outcome.chunkState === 'stale' ? 'stale' : 'missing';
}

async function resolveDetailImages(): Promise<void> {
  const detailId = state.detailId;
  const statuses = await Promise.all(
    state.detailImageUrls.map(async (url): Promise<SourceState> => {
      if (loadedImages.has(url)) return 'reuse';
      const settled = imageSettled.get(url);
      if (settled && settled !== 'new') return settled;
      if (await isLocallyCached(url)) {
        preCachedImages.add(url);
        return 'reuse';
      }
      return 'pending';
    }),
  );
  if (state.detailId !== detailId || state.view !== 'detail') return;
  state.detailImageUrls.forEach((url, index) => state.detailImageStates.set(url, statuses[index]));
  updateTrustPanel();
}

function resetDetailForLoad(item: MaterialSummary): void {
  state.detailOutcome = null;
  state.detailAvailability = 'loading';
  state.trustVerified = false;
  state.trustDecision = null;
  state.detailImageUrls = [item.image];
  if (!state.detailImageStates.has(item.image)) state.detailImageStates.set(item.image, 'pending');
  renderDetailPlaceholder('正在核验该材料的分块资料…', '核验中');
  updateTrustPanel();
}

function handleKnownUpdate(notice: UpdateNotice): void {
  if (notice.kind === 'missing') {
    state.detailAvailability = 'missing';
    renderDetailPlaceholder('该材料资料已不可用，不使用本地旧值冒充当前资料。', '资料缺失');
  } else {
    state.detailAvailability = 'stale';
    state.detailOutcome = {
      entry: state.detailId ? getCachedDetail(state.detailId) : null,
      chunkState: 'stale',
      remoteRevision: notice.remoteRevision,
      knownUpdate: true,
      verified: false,
      error: '新版本读取中',
    };
    renderDetailPlaceholder('检测到该材料有新版本，正在同步；旧规格与库存已停止展示。', '发现新版本');
  }
  if (state.detailId) setCardAvailability(state.detailId, 'updating');
  updateTrustPanel();
}

async function loadDetailForCurrent(): Promise<void> {
  const id = state.detailId;
  const item = id ? getRecord(id) : null;
  if (!id || !item) return;
  const request = ++state.detailRequest;
  resetDetailForLoad(item);
  const outcome = await loadMaterial(id, (notice) => {
    if (request === state.detailRequest && state.detailId === id) handleKnownUpdate(notice);
  });
  if (request !== state.detailRequest || state.detailId !== id || state.view !== 'detail') return;
  state.detailOutcome = outcome;
  if (outcome.entry && outcome.chunkState === 'stale') {
    renderDetailFailure(outcome);
    if (id) setCardAvailability(id, 'missing');
  } else if (outcome.entry) {
    const effectiveDetail =
      outcome.entry.revision === outcome.entry.data.revision
        ? outcome.entry.data
        : { ...outcome.entry.data, revision: outcome.entry.revision };
    renderDetailData(effectiveDetail);
    updateCatalogRecord(effectiveDetail);
    state.detailAvailability = 'ready';
    if (id) setCardAvailability(id, 'ready');
    if (outcome.knownUpdate) {
      showToast('已取得该材料的新版本，旧规格未继续展示。');
    } else if (!outcome.verified) {
      showToast('版本核验暂不可达，请查看可信度提示后再决定是否采信。');
    }
  } else {
    renderDetailFailure(outcome);
    if (id) setCardAvailability(id, 'missing');
  }
  if (outcome.entry) state.detailImageUrls = [outcome.entry.data.image];
  await resolveDetailImages();
  if (request !== state.detailRequest) return;
  updateTrustPanel();
  updateCatalogTrustSummary();
}

function renderRouteChrome(): void {
  const detailOpen = state.view === 'detail';
  backButton.hidden = !detailOpen;
  routeTitle.hidden = !detailOpen;
  brandCopy.hidden = detailOpen;
  const record = state.detailId ? getRecord(state.detailId) : null;
  routeTitle.textContent = record?.name ?? '材料详情';
  document.title = record ? `${record.name} · 再材` : '再材 · 可再利用材料目录';
}

function openDetail(id: string, options: { push?: boolean; initial?: boolean } = {}): void {
  const item = getRecord(id);
  if (!item) {
    showToast('未找到该材料，已返回目录。');
    history.replaceState(
      { gsb: true, view: 'catalog', filters: cloneFilters(state.filters), scrollY: state.catalogScroll },
      '',
      catalogUrl(),
    );
    showCatalog({ initial: true, fromPop: false });
    return;
  }

  const push = options.push ?? true;
  if (push) {
    const enteringFromCatalog = state.view === 'catalog';
    if (enteringFromCatalog) state.catalogScroll = window.scrollY;
    history.replaceState(
      {
        gsb: true,
        view: 'catalog',
        filters: cloneFilters(state.filters),
        scrollY: state.catalogScroll,
      },
      '',
      catalogUrl(),
    );
    history.pushState(
      {
        gsb: true,
        view: 'detail',
        id,
        filters: cloneFilters(state.filters),
        scrollY: state.catalogScroll,
        fromCatalog: enteringFromCatalog,
      },
      '',
      detailUrl(id),
    );
    telemetry.startNavigation('catalog-to-detail');
  }

  state.view = 'detail';
  state.detailId = id;
  state.detailImageUrls = [item.image];
  state.detailImageStates = new Map([
    [item.image, loadedImages.has(item.image) ? 'reuse' : (imageSettled.get(item.image) ?? 'pending')],
  ]);
  state.detailOutcome = null;
  state.detailAvailability = 'loading';
  state.trustVerified = false;
  state.trustDecision = null;
  catalogView.hidden = true;
  detailView.hidden = false;
  renderRouteChrome();
  renderDetailShell(item);
  window.scrollTo({ top: 0, behavior: 'auto' });
  document.body.dataset.view = 'detail';
  if (!options.initial) {
    const cache = getCachedDetail(id);
    if (cache) updateCatalogTrustSummary();
  }
  void loadDetailForCurrent();
}

function showCatalog(options: {
  scrollY?: number;
  filters?: Filters;
  initial?: boolean;
  fromPop?: boolean;
} = {}): void {
  if (options.filters) state.filters = validateFilters(options.filters);
  state.view = 'catalog';
  state.detailId = null;
  state.detailOutcome = null;
  state.detailAvailability = 'loading';
  state.trustDecision = null;
  state.trustVerified = false;
  detailView.hidden = true;
  catalogView.hidden = false;
  document.body.dataset.view = 'catalog';
  renderRouteChrome();
  applyFilters({ syncUrl: false });
  const targetScroll = options.scrollY ?? state.catalogScroll ?? 0;
  state.catalogScroll = targetScroll;
  const restore = (): void => {
    window.scrollTo({ top: targetScroll, behavior: 'auto' });
  };
  restore();
  requestAnimationFrame(() => {
    restore();
    telemetry.markRestored();
  });
  if (!options.fromPop && !options.initial) {
    syncCatalogHistory();
  } else if (options.initial) {
    telemetry.markRestored();
  }
  storeFilters();
}

function goToCatalog(): void {
  if (state.view === 'catalog') {
    window.scrollTo({ top: 0, behavior: 'auto' });
    return;
  }
  const current = history.state as
    | { fromCatalog?: boolean; filters?: Filters; scrollY?: number }
    | null;
  if (current?.fromCatalog) {
    history.back();
    return;
  }
  const filters = current?.filters ? validateFilters(current.filters) : state.filters;
  const scrollY = typeof current?.scrollY === 'number' ? current.scrollY : 0;
  history.replaceState(
    { gsb: true, view: 'catalog', filters, scrollY },
    '',
    catalogUrl(filters),
  );
  telemetry.startNavigation('detail-to-catalog');
  showCatalog({ filters, scrollY, fromPop: true });
}

function parseDetailPath(): string | null {
  const match = window.location.pathname.match(/^\/materials\/([a-z0-9-]+)\/?$/i);
  return match ? match[1] : null;
}

document.addEventListener('click', (event) => {
  const target = event.target;
  if (!(target instanceof Element)) return;

  const card = target.closest<HTMLAnchorElement>('a[data-material-id]');
  if (card) {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const id = card.dataset.materialId;
    if (id) openDetail(id);
    return;
  }

  const materialButton = target.closest<HTMLButtonElement>('[data-filter-material]');
  if (materialButton?.dataset.filterMaterial) {
    setFilter({ material: materialButton.dataset.filterMaterial });
    return;
  }

  const specButton = target.closest<HTMLButtonElement>('[data-filter-spec]');
  if (specButton?.dataset.filterSpec) {
    setFilter({ spec: specButton.dataset.filterSpec });
    return;
  }

  if (target.closest('#reset-filters') || target.closest('#empty-reset')) {
    state.filters = { material: 'all', spec: 'all' };
    applyFilters({ syncUrl: true });
    return;
  }

  if (target.closest('#back-button') || target.closest('[data-back-to-catalog]')) {
    event.preventDefault();
    goToCatalog();
    return;
  }

  if (target.closest('#brand-link')) {
    if (state.view === 'detail') {
      event.preventDefault();
      goToCatalog();
    }
    return;
  }

  const decision = target.closest<HTMLButtonElement>('[data-trust-decision]');
  if (decision?.dataset.trustDecision === 'accept' && state.trustVerified) {
    state.trustDecision = 'accept';
    applyTrustDecision();
    return;
  }
  if (decision?.dataset.trustDecision === 'reject') {
    state.trustDecision = 'reject';
    applyTrustDecision();
    return;
  }

  if (target.closest('[data-retry]')) {
    if (state.detailId) {
      state.detailOutcome = null;
      state.detailRequest += 1;
      void loadDetailForCurrent();
    }
  }
});

window.addEventListener('popstate', (event) => {
  const detailId = parseDetailPath();
  if (detailId) {
    const routeState = event.state as
      | { filters?: Filters; scrollY?: number }
      | null;
    if (routeState?.filters) state.filters = validateFilters(routeState.filters);
    if (typeof routeState?.scrollY === 'number') state.catalogScroll = routeState.scrollY;
    openDetail(detailId, { push: false });
    return;
  }
  const routeState = event.state as
    | { filters?: Filters; scrollY?: number }
    | null;
  telemetry.startNavigation('detail-to-catalog');
  showCatalog({
    filters: routeState?.filters ?? state.filters,
    scrollY: typeof routeState?.scrollY === 'number' ? routeState.scrollY : 0,
    fromPop: true,
  });
});

let scrollSaveFrame = 0;
window.addEventListener(
  'scroll',
  () => {
    if (state.view !== 'catalog' || scrollSaveFrame) return;
    scrollSaveFrame = requestAnimationFrame(() => {
      scrollSaveFrame = 0;
      state.catalogScroll = window.scrollY;
      try {
        sessionStorage.setItem('gsb-scroll-v1', String(state.catalogScroll));
      } catch {
        // Optional persistence only.
      }
    });
  },
  { passive: true },
);

function boot(): void {
  if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
  document.body.dataset.view = 'catalog';
  bindCatalogImages();
  const initialFilters = state.filters;
  applyFilters({ syncUrl: false });
  updateTrustPanel();

  const detailId = parseDetailPath();
  if (detailId) {
    const historyState = history.state as
      | { filters?: Filters; scrollY?: number; fromCatalog?: boolean }
      | null;
    if (historyState?.filters) state.filters = validateFilters(historyState.filters);
    if (typeof historyState?.scrollY === 'number') state.catalogScroll = historyState.scrollY;
    history.replaceState(
      {
        gsb: true,
        view: 'detail',
        id: detailId,
        filters: cloneFilters(state.filters),
        scrollY: state.catalogScroll,
        fromCatalog: false,
      },
      '',
      window.location.href,
    );
    openDetail(detailId, { push: false, initial: true });
  } else {
    let initialScroll = 0;
    try {
      initialScroll = Number(sessionStorage.getItem('gsb-scroll-v1') ?? 0);
    } catch {
      initialScroll = 0;
    }
    history.replaceState(
      {
        gsb: true,
        view: 'catalog',
        filters: initialFilters,
        scrollY: initialScroll,
      },
      '',
      catalogUrl(initialFilters),
    );
    showCatalog({ filters: initialFilters, scrollY: initialScroll, initial: true });
  }

  const allImages = [...new Set(catalogRecords.flatMap((item) => item.images))];
  const registerWorker = (): void => {
    if (!('serviceWorker' in navigator)) return;
    navigator.serviceWorker
      .register('/sw.js')
      .then(() => precacheImages(allImages))
      .catch(() => {
        // Service worker caching is an enhancement; the SPA still reuses live DOM and HTTP cache.
      });
  };
  if ('requestIdleCallback' in window) {
    window.requestIdleCallback(registerWorker, { timeout: 1200 });
  } else {
    setTimeout(registerWorker, 120);
  }

  const debugSnapshot = () => {
    const detail = state.detailId ? getRecord(state.detailId) : null;
    const visible = visibleRecords().map((item) => item.id);
    return {
      ...telemetry.snapshot(),
      route: state.view,
      detailId: state.detailId,
      filters: cloneFilters(state.filters),
      scrollY: window.scrollY,
      catalogScroll: state.catalogScroll,
      visibleIds: visible,
      visibleCount: visible.length,
      firstVisibleId: visible[0] ?? null,
      catalogStructure: [...catalogList.querySelectorAll<HTMLAnchorElement>('.material-card')]
        .filter((card) => !card.hidden)
        .map((card) => card.dataset.materialId),
      detail: detail
        ? {
            name: detail.name,
            stock: (() => {
              const node = detailView.querySelector<HTMLElement>('[data-detail-stock]');
              return node?.textContent ?? null;
            })(),
            trustState: detailView.querySelector<HTMLElement>('[data-trust-panel]')?.dataset.state ?? null,
            trustVerified: state.trustVerified,
            decision: state.trustDecision,
            availability: state.detailAvailability,
            chunkState: state.detailOutcome?.chunkState ?? null,
            revision: state.detailOutcome?.entry?.revision ?? null,
          }
        : null,
      cache: {
        entries: getCachedDetails().size,
        images: loadedImages.size,
      },
    };
  };

  const debugApi = {
    snapshot: debugSnapshot,
    openMaterial: (id: string) => openDetail(id),
    showCatalog: () => goToCatalog(),
    setFilters: (material: string, spec: string) => {
      state.filters = validateFilters({ material, spec });
      applyFilters({ syncUrl: true });
    },
    resetMetrics: () => telemetry.reset(),
  };
  (window as Window & { __GSB__?: typeof debugApi }).__GSB__ = debugApi;
}

boot();
