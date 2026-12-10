import type {
  CatalogIndex,
  CatalogIndexItem,
  ComponentRecord,
  OpenSample,
  WorkbenchApi,
} from './types';

const scriptAt = performance.now();
const datasetId = new URLSearchParams(window.location.search).get('dataset') === 'triple' ? 'triple' : 'base';
const indexUrl = new URL(`data/ledger/${datasetId}/index.json`, document.baseURI).toString();

const searchInput = document.querySelector<HTMLInputElement>('#search-input')!;
const locationSelect = document.querySelector<HTMLSelectElement>('#location-select')!;
const datasetSelect = document.querySelector<HTMLSelectElement>('#dataset-select')!;
const resetFiltersButton = document.querySelector<HTMLButtonElement>('#reset-filters')!;
const resultList = document.querySelector<HTMLDivElement>('#result-list')!;
const listLoading = document.querySelector<HTMLDivElement>('#list-loading')!;
const emptyState = document.querySelector<HTMLDivElement>('#empty-state')!;
const emptyDetail = document.querySelector<HTMLParagraphElement>('#empty-detail')!;
const resultCount = document.querySelector<HTMLElement>('#result-count')!;
const filterSummary = document.querySelector<HTMLSpanElement>('#filter-summary')!;
const detailBody = document.querySelector<HTMLDivElement>('#detail-body')!;
const detailTitle = document.querySelector<HTMLHeadingElement>('#detail-title')!;
const detailClose = document.querySelector<HTMLButtonElement>('#detail-close')!;
const buildStatus = document.querySelector<HTMLSpanElement>('#build-status')!;
const reuseCount = document.querySelector<HTMLSpanElement>('#reuse-count')!;

const initialDetailHtml = detailBody.innerHTML;
const detailCache = new Map<string, ComponentRecord>();
const inflightDetails = new Map<string, Promise<ComponentRecord>>();
const openSamples: OpenSample[] = [];
const reuseStorageKey = `demolition-reuse-list:${datasetId}`;

function loadReuseKeys(): Set<string> {
  try {
    const raw = window.localStorage.getItem(reuseStorageKey);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === 'string') : []);
  } catch {
    return new Set();
  }
}

const reuseKeys = loadReuseKeys();
let catalog: CatalogIndex | null = null;
let filteredItems: CatalogIndexItem[] = [];
let selectedKey: string | null = null;
let currentRecord: ComponentRecord | null = null;
let filterFrame = 0;

const timing: WorkbenchApi['timing'] = {
  scriptAt,
  indexStartAt: performance.now(),
  indexResponseAt: null,
  renderAt: null,
  readyAt: null,
};

const api: WorkbenchApi = {
  ready: false,
  dataset: datasetId,
  timing,
  openSamples,
  lastOpen: null,
  getFilteredKeys: () => filteredItems.map((item) => item.k),
  getRecord: (key) => detailCache.get(key),
  openRecord: (key) => openRecord(key),
  closeDetail: () => closeDetail(),
  resetFilters: () => resetFilters(),
  getReuseKeys: () => [...reuseKeys],
};

window.__WORKBENCH__ = api;

function escapeHtml(value: unknown): string {
  return String(value ?? '').replace(/[&<>"']/g, (character) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  })[character] ?? character);
}

function normalizeSearch(value: string): string {
  return value.normalize('NFKC').toLowerCase().replace(/[\s\-_/／\\.,，。、:：;；()（）[\]【】]+/g, '');
}

function updateReuseCount(): void {
  reuseCount.textContent = `再利用清单 ${reuseKeys.size}`;
}

function persistReuseKeys(): void {
  try {
    window.localStorage.setItem(reuseStorageKey, JSON.stringify([...reuseKeys]));
  } catch {
    // The workbench remains usable when storage is unavailable.
  }
  updateReuseCount();
}

updateReuseCount();

function rowTemplate(item: CatalogIndexItem): string {
  const dimensionText = `${item.dims[0]} × ${item.dims[1]} × ${item.dims[2]} mm`;
  return `
    <button type="button" class="component-row" role="listitem" data-key="${escapeHtml(item.k)}"
      data-component-id="${escapeHtml(item.id)}" aria-selected="false">
      <span class="row-main">
        <span class="row-title">
          <span class="row-id">${escapeHtml(item.id)}</span>
          <span class="row-no">台账 ${escapeHtml(item.no)}</span>
        </span>
        <span class="row-location">${escapeHtml(item.loc)}</span>
        <span class="row-meta">
          <span class="material-chip">${escapeHtml(item.mat)}</span>
          <span class="dimension-chip">${escapeHtml(dimensionText)}</span>
          <span class="code-chip">${escapeHtml(item.code)}</span>
        </span>
      </span>
      <span class="row-side">
        <span class="conclusion-badge" data-conclusion="${escapeHtml(item.conclusionCode)}">${escapeHtml(item.conclusion)}</span>
        <span class="row-arrow" aria-hidden="true">›</span>
      </span>
    </button>`;
}

function applyFilters(): void {
  if (!catalog) return;
  const query = normalizeSearch(searchInput.value);
  const locationCode = locationSelect.value;

  filteredItems = catalog.items.filter((item) => {
    if (locationCode && item.code !== locationCode) return false;
    if (!query) return true;
    const haystack = normalizeSearch([
      item.k,
      item.no,
      item.id,
      item.b,
      item.code,
      item.loc,
      item.floor,
      item.matCode,
      item.mat,
      item.conclusion,
    ].join(' '));
    return haystack.includes(query);
  });

  resultCount.textContent = String(filteredItems.length);
  const parts: string[] = [];
  if (locationCode) {
    const option = locationSelect.selectedOptions[0];
    if (option) parts.push(option.textContent ?? locationCode);
  }
  if (searchInput.value.trim()) parts.push(`关键词“${searchInput.value.trim()}”`);
  filterSummary.textContent = parts.length ? `当前条件：${parts.join(' · ')}` : '当前条件：全部原建筑位置';

  if (filteredItems.length === 0) {
    resultList.innerHTML = '';
    resultList.hidden = true;
    emptyState.hidden = false;
    emptyDetail.textContent = searchInput.value.trim()
      ? `没有找到与“${searchInput.value.trim()}”匹配的构件，可改用位置编号或清空关键词。`
      : '所选原建筑位置下没有台账记录，请选择其他位置。';
  } else {
    emptyState.hidden = true;
    resultList.hidden = false;
    resultList.innerHTML = filteredItems.map(rowTemplate).join('');
    resultList.setAttribute('aria-busy', 'false');
    for (const row of resultList.querySelectorAll<HTMLElement>('.component-row')) {
      if (row.dataset.key === selectedKey) row.setAttribute('aria-selected', 'true');
    }
  }

  listLoading.hidden = true;
  const scrollRegion = document.querySelector<HTMLDivElement>('#list-scroll');
  if (scrollRegion) scrollRegion.scrollTop = 0;
}

function scheduleFilter(): void {
  cancelAnimationFrame(filterFrame);
  filterFrame = requestAnimationFrame(() => applyFilters());
}

function resetFilters(): void {
  searchInput.value = '';
  locationSelect.value = '';
  applyFilters();
  searchInput.focus();
}

function populateLocationOptions(): void {
  if (!catalog) return;
  const fragment = document.createDocumentFragment();
  for (const location of catalog.locations) {
    const option = document.createElement('option');
    option.value = location.code;
    option.textContent = `${location.label}（${location.count} 条）`;
    fragment.append(option);
  }
  locationSelect.append(fragment);
  datasetSelect.value = catalog.dataset;
  datasetSelect.options[0].textContent = `原始量 · ${catalog.dataset === 'base' ? catalog.count : 240} 条`;
  datasetSelect.options[1].textContent = `三倍量 · ${catalog.dataset === 'triple' ? catalog.count : 720} 条`;
}

function detailTemplate(record: ComponentRecord): string {
  const reused = reuseKeys.has(`${record.dataset}:${record.key}`);
  const photoRatio = record.photo.widthPx / record.photo.heightPx;
  return `
    <article class="detail-content" elementtiming="detail-content" data-open-key="${escapeHtml(record.key)}" aria-label="构件详情">
      <div class="detail-headline">
        <p class="eyebrow">台账行号 ${escapeHtml(record.recordNo)}</p>
        <h3 class="detail-component-id" data-field="componentId">${escapeHtml(record.componentId)}</h3>
        <p class="detail-location" data-field="location">${escapeHtml(record.locationLabel)}</p>
      </div>

      <div class="detail-photo">
        <div class="detail-photo-frame" style="--photo-ratio:${photoRatio.toFixed(4)}">
          <img src="${escapeHtml(record.photo.src)}" alt="${escapeHtml(record.photo.caption)}"
            width="${record.photo.widthPx}" height="${record.photo.heightPx}" loading="eager" fetchpriority="high">
        </div>
        <p class="photo-caption">${escapeHtml(record.photo.caption)}</p>
      </div>

      <dl class="field-grid">
        <dt>尺寸</dt>
        <dd class="field-value" data-field="dimensions">${escapeHtml(record.dimensions.text)}</dd>
        <dt>材料类别</dt>
        <dd class="field-value" data-field="materialCategory">${escapeHtml(record.materialCategory)}</dd>
        <dt>原建筑</dt>
        <dd class="field-value" data-field="building">${escapeHtml(record.building)}</dd>
        <dt>位置编号</dt>
        <dd class="field-value mono" data-field="locationCode">${escapeHtml(record.locationCode)}</dd>
        <dt>照片尺寸</dt>
        <dd class="field-value mono" data-field="photoSize">${record.photo.widthPx} × ${record.photo.heightPx} px</dd>
        <dt>体量参考</dt>
        <dd class="field-value mono">${record.dimensions.volumeM3.toFixed(2)} m³</dd>
      </dl>

      <section class="conclusion-card" data-code="${escapeHtml(record.inspection.conclusionCode)}">
        <div class="conclusion-top">
          <span class="conclusion-label" data-field="conclusion">${escapeHtml(record.inspection.conclusionLabel)}</span>
          <span class="grade-badge">检测等级 ${escapeHtml(record.inspection.grade)}</span>
        </div>
        <dl class="inspection-meta">
          <div><dt>检测时间</dt><dd data-field="checkedAt">${escapeHtml(record.inspection.checkedAt)}</dd></div>
          <div><dt>检测人</dt><dd data-field="inspector">${escapeHtml(record.inspection.inspector)}</dd></div>
        </dl>
        <p class="conclusion-summary" data-field="inspectionSummary">${escapeHtml(record.inspection.summary)}</p>
        <p class="reuse-recommendation" data-field="reuseRecommendation">判定建议：${escapeHtml(record.reuseRecommendation)}</p>
      </section>

      <section class="remark-block">
        <h4>检测结论备注</h4>
        <p data-field="remark">${escapeHtml(record.remark)}</p>
      </section>

      <div class="detail-actions">
        <button type="button" class="button primary" data-action="toggle-reuse" aria-pressed="${reused}">
          ${reused ? '已加入再利用清单（点击移除）' : '加入再利用清单'}
        </button>
        <button type="button" class="button" data-action="prev">上一条</button>
        <button type="button" class="button" data-action="next">下一条</button>
      </div>
    </article>`;
}

function paintDetail(record: ComponentRecord, sample: OpenSample): void {
  currentRecord = record;
  selectedKey = record.key;
  detailTitle.textContent = record.componentId;
  detailClose.hidden = false;
  detailBody.innerHTML = detailTemplate(record);
  void detailBody.offsetWidth;
  sample.commitAt = performance.now();

  for (const row of resultList.querySelectorAll<HTMLElement>('.component-row')) {
    row.setAttribute('aria-selected', row.dataset.key === record.key ? 'true' : 'false');
  }

  requestAnimationFrame((frameTime) => {
    sample.frameAt = frameTime;
    sample.latencyMs = Math.max(0.1, frameTime - sample.clickAt);
    sample.firstFrameRatio = sample.latencyMs > 0 ? (sample.frameAt - sample.clickAt) / sample.latencyMs : 1;
    sample.complete = true;
    api.lastOpen = sample;
  });
}

function paintDetailError(sample: OpenSample, message: string): void {
  detailBody.innerHTML = `
    <div class="detail-error" role="alert">
      <h3>详情读取失败</h3>
      <p>${escapeHtml(message)}</p>
      <button type="button" class="button primary" data-action="retry" data-key="${escapeHtml(sample.key)}">重试</button>
    </div>`;
  detailClose.hidden = false;
  sample.complete = true;
  sample.error = message;
  sample.latencyMs = Math.max(0.1, performance.now() - sample.clickAt);
  sample.firstFrameRatio = 0;
  api.lastOpen = sample;
}

async function loadDetail(key: string): Promise<ComponentRecord> {
  const cached = detailCache.get(key);
  if (cached) return cached;
  const existing = inflightDetails.get(key);
  if (existing) return existing;

  const promise = fetch(new URL(`data/ledger/${datasetId}/details/${encodeURIComponent(key)}.json`, document.baseURI), {
    headers: { Accept: 'application/json' },
    cache: 'no-store',
  }).then(async (response) => {
    if (!response.ok) throw new Error(`详情资源 HTTP ${response.status}`);
    const record = await response.json() as ComponentRecord;
    detailCache.set(key, record);
    return record;
  }).finally(() => {
    inflightDetails.delete(key);
  });
  inflightDetails.set(key, promise);
  return promise;
}

async function openRecord(key: string, clickAt?: number): Promise<OpenSample> {
  const item = catalog?.items.find((candidate) => candidate.k === key);
  const sample: OpenSample = {
    key,
    recordNo: item?.no ?? key,
    componentId: item?.id ?? key,
    clickAt: clickAt ?? performance.now(),
    requestStartAt: null,
    dataAt: null,
    commitAt: 0,
    frameAt: 0,
    paintAt: 0,
    latencyMs: 0,
    firstFrameRatio: 0,
    source: detailCache.has(key) ? 'cache' : 'network',
    complete: false,
  };
  openSamples.push(sample);
  api.lastOpen = sample;

  if (item) {
    selectedKey = key;
    for (const row of resultList.querySelectorAll<HTMLElement>('.component-row')) {
      row.setAttribute('aria-selected', row.dataset.key === key ? 'true' : 'false');
    }
  }

  try {
    sample.requestStartAt = performance.now();
    const record = await loadDetail(key);
    sample.dataAt = performance.now();
    sample.source = detailCache.has(key) && sample.requestStartAt !== null && sample.dataAt !== null &&
      sample.dataAt - sample.requestStartAt < 1 ? 'cache' : sample.source;
    paintDetail(record, sample);
    return sample;
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    paintDetailError(sample, message);
    return sample;
  }
}

function closeDetail(): void {
  selectedKey = null;
  currentRecord = null;
  detailBody.innerHTML = initialDetailHtml;
  detailTitle.textContent = '选择一条构件';
  detailClose.hidden = true;
  for (const row of resultList.querySelectorAll<HTMLElement>('.component-row')) {
    row.setAttribute('aria-selected', 'false');
  }
}

function navigateDetail(delta: number): void {
  if (filteredItems.length === 0) return;
  const currentIndex = selectedKey ? filteredItems.findIndex((item) => item.k === selectedKey) : -1;
  const nextIndex = currentIndex === -1
    ? (delta > 0 ? 0 : filteredItems.length - 1)
    : (currentIndex + delta + filteredItems.length) % filteredItems.length;
  void openRecord(filteredItems[nextIndex].k);
}

resultList.addEventListener('click', (event) => {
  const row = (event.target as Element | null)?.closest<HTMLElement>('.component-row');
  if (!row || !resultList.contains(row) || !row.dataset.key) return;
  void openRecord(row.dataset.key, (event as MouseEvent).timeStamp);
});

detailBody.addEventListener('click', (event) => {
  const button = (event.target as Element | null)?.closest<HTMLButtonElement>('button[data-action]');
  if (!button) return;
  const action = button.dataset.action;
  if (action === 'toggle-reuse' && currentRecord) {
    const storageKey = `${currentRecord.dataset}:${currentRecord.key}`;
    if (reuseKeys.has(storageKey)) reuseKeys.delete(storageKey);
    else reuseKeys.add(storageKey);
    persistReuseKeys();
    button.setAttribute('aria-pressed', String(reuseKeys.has(storageKey)));
    button.textContent = reuseKeys.has(storageKey)
      ? '已加入再利用清单（点击移除）'
      : '加入再利用清单';
  } else if (action === 'prev') {
    navigateDetail(-1);
  } else if (action === 'next') {
    navigateDetail(1);
  } else if (action === 'retry' && button.dataset.key) {
    void openRecord(button.dataset.key);
  }
});

detailClose.addEventListener('click', () => closeDetail());
resetFiltersButton.addEventListener('click', () => resetFilters());
searchInput.addEventListener('input', scheduleFilter);
locationSelect.addEventListener('change', () => applyFilters());
datasetSelect.addEventListener('change', () => {
  const url = new URL(window.location.href);
  url.searchParams.set('dataset', datasetSelect.value);
  window.location.assign(url.toString());
});
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && currentRecord) closeDetail();
});

try {
  const paintObserver = new PerformanceObserver((list) => {
    for (const entry of list.getEntries()) {
      const timingEntry = entry as PerformanceEntry & {
        element?: HTMLElement;
        renderTime?: number;
      };
      const key = timingEntry.element?.dataset.openKey;
      if (!key) continue;
      const sample = openSamples.find((candidate) => candidate.key === key && candidate.paintAt === 0);
      if (sample) sample.paintAt = timingEntry.renderTime || entry.startTime;
    }
  });
  paintObserver.observe({ type: 'element', buffered: true });
} catch {
  // Element Timing is optional; rAF marks remain the timing source.
}

async function boot(): Promise<void> {
  try {
    const response = await fetch(indexUrl, { headers: { Accept: 'application/json' }, cache: 'no-store' });
    if (!response.ok) throw new Error(`索引 HTTP ${response.status}`);
    catalog = await response.json() as CatalogIndex;
    timing.indexResponseAt = performance.now();
    populateLocationOptions();
    applyFilters();
    timing.renderAt = performance.now();
    timing.readyAt = performance.now();
    api.ready = true;
    buildStatus.dataset.state = 'ready';
    buildStatus.textContent = `台账就绪 · ${catalog.count} 条`;
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    listLoading.hidden = true;
    emptyState.hidden = false;
    emptyDetail.textContent = `台账索引加载失败：${message}。请确认本地静态服务与 data/ledger 产物完整。`;
    buildStatus.dataset.state = 'error';
    buildStatus.textContent = '台账载入失败';
  }
}

void boot();
