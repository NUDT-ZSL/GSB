import './styles.css';
import { auditEntries, auditEntry, resultOrderFingerprint } from './core/audit.js';
import { probeDocument, readBlockTree } from './core/dom-inspect.js';
import { renderAcceptedCard, renderRejectedCard } from './core/dom-renderer.js';
import type {
  EntryAuditResult,
  EntryInput,
  IssueCode,
  RuntimeCorpusFile,
} from './core/types.js';

export type ProfileId = '060' | '240';
export type FilterId = 'all' | 'accepted' | 'rejected';

export interface BenchmarkStats {
  count: number;
  p50Ms: number;
  p95Ms: number;
  p99Ms: number;
  maxMs: number;
  samplesMs: number[];
}

export interface WorkbookApi {
  apiVersion: number;
  loadProfile: (profile: ProfileId) => Promise<Record<string, number | string>>;
  loadEntries: (entries: EntryInput[]) => Promise<Record<string, number | string>>;
  setFilter: (filter: FilterId) => void;
  setQuery: (query: string) => void;
  snapshot: () => {
    profile: ProfileId;
    total: number;
    accepted: number;
    rejected: number;
    byCode: Record<IssueCode, number>;
    readyAtMs: number;
    paintedAtMs: number;
    fingerprint: string;
    cards: Array<{ id: string; verdict: 'accepted' | 'rejected'; issueCodes: IssueCode[]; issueCount: number }>;
  };
  getCardTree: (id: string) => {
    id: string;
    verdict: 'accepted' | 'rejected';
    headerLinks: Array<{ role: string | null; href: string | null; text: string | null }>;
    blocks: Array<{ id: string; role: string; tree: ReturnType<typeof readBlockTree> }>;
  };
  getDomProbe: () => ReturnType<typeof probeDocument>;
  benchmark: () => BenchmarkStats;
  getReport: () => Record<string, unknown>;
}

declare global {
  interface Window {
    __MATH_WORKBOOK__?: WorkbookApi;
  }
}

function percentile(sortedAsc: number[], ratio: number): number {
  if (sortedAsc.length === 0) return 0;
  const index = Math.min(sortedAsc.length - 1, Math.ceil(sortedAsc.length * ratio) - 1);
  return sortedAsc[index] ?? 0;
}

function benchmarkEntries(entries: EntryInput[]): BenchmarkStats {
  const samplesMs = entries.map((entry) => {
    const start = performance.now();
    auditEntry(entry);
    return performance.now() - start;
  });
  const sorted = [...samplesMs].sort((left, right) => left - right);
  return {
    count: entries.length,
    p50Ms: Number(percentile(sorted, 0.5).toFixed(4)),
    p95Ms: Number(percentile(sorted, 0.95).toFixed(4)),
    p99Ms: Number(percentile(sorted, 0.99).toFixed(4)),
    maxMs: Number((sorted[sorted.length - 1] ?? 0).toFixed(4)),
    samplesMs: samplesMs.map((value) => Number(value.toFixed(4))),
  };
}

function normalizeEntries(input: unknown): EntryInput[] {
  if (Array.isArray(input)) return input as EntryInput[];
  if (input && typeof input === 'object' && Array.isArray((input as RuntimeCorpusFile).entries)) {
    return (input as RuntimeCorpusFile).entries;
  }
  throw new Error('输入必须是条目数组或包含 entries 的语料文件');
}

export async function mountWorkbook(root: HTMLElement): Promise<WorkbookApi> {
  const shell = document.createElement('div');
  shell.className = 'app-shell';
  shell.dataset.ready = 'false';
  root.appendChild(shell);

  const header = document.createElement('header');
  header.className = 'site-header';
  const headerText = document.createElement('div');
  const eyebrow = document.createElement('p');
  eyebrow.className = 'eyebrow';
  eyebrow.textContent = 'MATH WORKBOOK RELEASE AUDIT';
  const title = document.createElement('h1');
  title.textContent = '数学练习册发布审核台';
  const note = document.createElement('p');
  note.className = 'header-note';
  note.textContent = '逐条目核验受控数学层级、站内题号与解析去向、图片来源和非规范属性；采信条目进入发布页，退回条目附类别与精确位置。';
  headerText.append(eyebrow, title, note);

  const readinessPill = document.createElement('div');
  readinessPill.className = 'readiness-pill';
  readinessPill.dataset.ready = 'false';
  const readinessDot = document.createElement('span');
  readinessDot.className = 'readiness-dot';
  const readinessText = document.createElement('span');
  readinessText.textContent = '正在载入语料';
  readinessPill.append(readinessDot, readinessText);
  header.append(headerText, readinessPill);
  shell.appendChild(header);

  const summaryGrid = document.createElement('section');
  summaryGrid.className = 'summary-grid';
  const summaryRefs: Record<'total' | 'accepted' | 'rejected' | 'attribute' | 'reference' | 'degradation', HTMLElement> = {} as never;
  const summaryDefinitions: Array<{ key: keyof typeof summaryRefs; label: string; className?: string }> = [
    { key: 'total', label: '条目总数' },
    { key: 'accepted', label: '采信上线', className: 'accepted-summary' },
    { key: 'rejected', label: '退回改写', className: 'rejected-summary' },
    { key: 'attribute', label: '属性名解释' },
    { key: 'reference', label: '引用去向' },
    { key: 'degradation', label: '可见内容退化' },
  ];
  for (const definition of summaryDefinitions) {
    const card = document.createElement('div');
    card.className = `summary-card ${definition.className ?? ''}`;
    const label = document.createElement('span');
    label.className = 'summary-label';
    label.textContent = definition.label;
    const value = document.createElement('strong');
    value.className = 'summary-value';
    value.textContent = '0';
    card.append(label, value);
    summaryGrid.appendChild(card);
    summaryRefs[definition.key] = value;
  }
  shell.appendChild(summaryGrid);

  const toolbar = document.createElement('section');
  toolbar.className = 'toolbar';
  toolbar.setAttribute('aria-label', '批次与筛选工具');

  const profileGroup = document.createElement('div');
  profileGroup.className = 'toolbar-group';
  const profileLabel = document.createElement('label');
  profileLabel.htmlFor = 'profile-select';
  profileLabel.className = 'summary-label';
  profileLabel.textContent = '语料规模';
  const profileSelect = document.createElement('select');
  profileSelect.id = 'profile-select';
  profileSelect.className = 'dataset-select';
  for (const profile of ['240', '060'] as ProfileId[]) {
    const option = document.createElement('option');
    option.value = profile;
    option.textContent = profile === '240' ? '240 条全量批' : '60 条边界批';
    profileSelect.appendChild(option);
  }
  profileGroup.append(profileLabel, profileSelect);

  const filterGroup = document.createElement('div');
  filterGroup.className = 'toolbar-group';
  const filterButtons: Record<FilterId, HTMLButtonElement> = {} as never;
  for (const filter of ['all', 'accepted', 'rejected'] as FilterId[]) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'filter-button';
    button.dataset.filter = filter;
    button.setAttribute('aria-pressed', filter === 'all' ? 'true' : 'false');
    button.textContent = filter === 'all' ? '全部条目' : filter === 'accepted' ? '仅采信' : '仅退回';
    filterGroup.appendChild(button);
    filterButtons[filter] = button;
  }

  const searchInput = document.createElement('input');
  searchInput.className = 'search-input';
  searchInput.type = 'search';
  searchInput.placeholder = '搜索编号、题号、类别或正文';
  searchInput.setAttribute('aria-label', '搜索条目');

  const spacer = document.createElement('div');
  spacer.className = 'toolbar-spacer';

  const importButton = document.createElement('button');
  importButton.type = 'button';
  importButton.className = 'control-button';
  importButton.textContent = '导入 JSON 语料';
  const fileInput = document.createElement('input');
  fileInput.type = 'file';
  fileInput.accept = '.json,application/json';
  fileInput.hidden = true;

  const exportButton = document.createElement('button');
  exportButton.type = 'button';
  exportButton.className = 'control-button';
  exportButton.textContent = '导出裁定 JSON';

  toolbar.append(profileGroup, filterGroup, searchInput, spacer, importButton, fileInput, exportButton);
  shell.appendChild(toolbar);

  const statusLine = document.createElement('p');
  statusLine.className = 'status-line';
  statusLine.dataset.role = 'status';
  statusLine.textContent = '等待载入语料。';
  shell.appendChild(statusLine);

  const cardList = document.createElement('main');
  cardList.className = 'card-list';
  cardList.id = 'card-list';
  cardList.setAttribute('aria-live', 'polite');
  const loading = document.createElement('div');
  loading.className = 'loading-state';
  loading.textContent = '正在读取本地题库语料并执行逐条裁定…';
  cardList.appendChild(loading);
  shell.appendChild(cardList);

  const reportPanel = document.createElement('section');
  reportPanel.className = 'report-panel';
  const reportTitle = document.createElement('h2');
  reportTitle.textContent = '本批裁定台账';
  const reportGrid = document.createElement('div');
  reportGrid.className = 'report-grid';
  reportPanel.append(reportTitle, reportGrid);
  shell.appendChild(reportPanel);

  let profile: ProfileId = new URLSearchParams(window.location.search).get('profile') === '060' ? '060' : '240';
  profileSelect.value = profile;
  let entries: EntryInput[] = [];
  let results: EntryAuditResult[] = [];
  let filter: FilterId = 'all';
  let query = '';
  let readyAtMs = 0;
  let paintedAtMs = 0;
  let entryScriptMutations = 0;

  const scriptObserver = new MutationObserver((mutations) => {
    for (const mutation of mutations) {
      for (const addedNode of Array.from(mutation.addedNodes)) {
        if (addedNode.nodeType === Node.ELEMENT_NODE && (addedNode as Element).tagName === 'SCRIPT') {
          entryScriptMutations += 1;
        }
      }
    }
  });
  scriptObserver.observe(document.documentElement, { childList: true, subtree: true });

  function updateSummary(): void {
    const accepted = results.filter((result) => result.verdict === 'accepted').length;
    const rejected = results.length - accepted;
    const byCode: Record<IssueCode, number> = {
      ATTRIBUTE_NAME: 0,
      REFERENCE_DESTINATION: 0,
      CONTENT_DEGRADATION: 0,
    };
    for (const result of results) {
      for (const issue of result.issues) byCode[issue.code] += 1;
    }
    summaryRefs.total.textContent = String(results.length);
    summaryRefs.accepted.textContent = String(accepted);
    summaryRefs.rejected.textContent = String(rejected);
    summaryRefs.attribute.textContent = String(byCode.ATTRIBUTE_NAME);
    summaryRefs.reference.textContent = String(byCode.REFERENCE_DESTINATION);
    summaryRefs.degradation.textContent = String(byCode.CONTENT_DEGRADATION);

    reportGrid.replaceChildren();
    const fingerprint = resultOrderFingerprint(results);
    const reportItems: Array<[string, string]> = [
      ['处理顺序指纹', fingerprint],
      ['裁定耗时 p95', `${benchmarkEntries(entries).p95Ms.toFixed(3)} ms`],
      ['单条最长', `${benchmarkEntries(entries).maxMs.toFixed(3)} ms`],
      ['页面就绪时间', readyAtMs ? `${readyAtMs.toFixed(1)} ms` : '—'],
      ['双帧绘制时间', paintedAtMs ? `${paintedAtMs.toFixed(1)} ms` : '—'],
    ];
    for (const [label, value] of reportItems) {
      const item = document.createElement('div');
      item.className = 'report-item';
      const strong = document.createElement('strong');
      strong.textContent = value;
      const span = document.createElement('span');
      span.textContent = label;
      item.append(strong, span);
      reportGrid.appendChild(item);
    }
  }

  function applyVisibility(): void {
    const normalizedQuery = query.trim().toLocaleLowerCase('zh-CN');
    let visible = 0;
    for (const card of Array.from(cardList.querySelectorAll<HTMLElement>('[data-entry-id]'))) {
      const verdict = card.dataset.verdict as 'accepted' | 'rejected' | undefined;
      const matchesFilter = filter === 'all' || verdict === filter;
      const matchesQuery = normalizedQuery.length === 0 || (card.textContent?.toLocaleLowerCase('zh-CN').includes(normalizedQuery) ?? false);
      card.hidden = !(matchesFilter && matchesQuery);
      if (!card.hidden) visible += 1;
    }
    statusLine.textContent = `显示 ${visible} / ${results.length} 条；全部 ${results.length} 条均保留在 DOM 与裁定台账中，筛选只改变可见性。`;
  }

  function renderCards(): void {
    cardList.replaceChildren();
    const resultById = new Map(results.map((result) => [result.id, result]));
    const fragment = document.createDocumentFragment();
    for (const entry of entries) {
      const result = resultById.get(entry.id);
      if (!result) throw new Error(`缺少 ${entry.id} 的裁定结果`);
      const card = result.verdict === 'accepted' && result.model
        ? renderAcceptedCard(result.model, document)
        : renderRejectedCard(entry, result, document);
      fragment.appendChild(card);
    }
    cardList.appendChild(fragment);
    applyVisibility();
  }

  function markReady(): void {
    readyAtMs = performance.now();
    shell.dataset.ready = 'true';
    readinessPill.dataset.ready = 'true';
    readinessText.textContent = `已可交互 · ${results.length} 条已裁定`;
    updateSummary();
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        paintedAtMs = performance.now();
        shell.dataset.painted = 'true';
        updateSummary();
      });
    });
  }

  async function loadEntriesData(nextEntries: EntryInput[]): Promise<Record<string, number | string>> {
    entries = nextEntries.map((entry) => ({
      id: entry.id,
      bankId: entry.bankId,
      provider: entry.provider,
      questionNumber: entry.questionNumber,
      questionUrl: entry.questionUrl,
      analysisUrl: entry.analysisUrl,
      sourceUrl: entry.sourceUrl,
      blocks: entry.blocks,
      ...(entry.attributes ? { attributes: entry.attributes } : {}),
    }));
    results = auditEntries(entries);
    renderCards();
    markReady();
    return {
      total: results.length,
      accepted: results.filter((result) => result.verdict === 'accepted').length,
      rejected: results.filter((result) => result.verdict === 'rejected').length,
      fingerprint: resultOrderFingerprint(results),
    };
  }

  async function loadProfile(nextProfile: ProfileId): Promise<Record<string, number | string>> {
    profile = nextProfile;
    profileSelect.value = nextProfile;
    shell.dataset.ready = 'false';
    readinessPill.dataset.ready = 'false';
    readinessText.textContent = '正在载入语料';
    cardList.replaceChildren();
    const loadingState = document.createElement('div');
    loadingState.className = 'loading-state';
    loadingState.textContent = '正在读取本地题库语料并执行逐条裁定…';
    cardList.appendChild(loadingState);
    try {
      const response = await fetch(`/data/entries-${nextProfile}.json`, { cache: 'no-store' });
      if (!response.ok) throw new Error(`语料加载失败：HTTP ${response.status}`);
      const data = (await response.json()) as RuntimeCorpusFile;
      return await loadEntriesData(normalizeEntries(data));
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      cardList.replaceChildren();
      const errorBox = document.createElement('div');
      errorBox.className = 'error-state';
      errorBox.textContent = `语料或渲染失败：${message}`;
      cardList.appendChild(errorBox);
      readinessText.textContent = '载入失败';
      throw error;
    }
  }

  for (const [buttonFilter, button] of Object.entries(filterButtons) as Array<[FilterId, HTMLButtonElement]>) {
    button.addEventListener('click', () => {
      filter = buttonFilter;
      for (const [candidate, candidateButton] of Object.entries(filterButtons) as Array<[FilterId, HTMLButtonElement]>) {
        candidateButton.setAttribute('aria-pressed', candidate === filter ? 'true' : 'false');
      }
      applyVisibility();
    });
  }

  searchInput.addEventListener('input', () => {
    query = searchInput.value;
    applyVisibility();
  });

  profileSelect.addEventListener('change', () => {
    void loadProfile(profileSelect.value as ProfileId);
  });

  importButton.addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', async () => {
    const file = fileInput.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      const data = JSON.parse(text) as unknown;
      await loadEntriesData(normalizeEntries(data));
      readinessText.textContent = `已导入 ${file.name}`;
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      readinessText.textContent = '导入失败';
      alert(`导入失败：${message}`);
    } finally {
      fileInput.value = '';
    }
  });

  exportButton.addEventListener('click', () => {
    const report = api.getReport();
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `math-workbook-audit-${profile}.json`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });

  const api: WorkbookApi = {
    apiVersion: 1,
    loadProfile,
    loadEntries: loadEntriesData,
    setFilter(nextFilter) {
      filter = nextFilter;
      filterButtons[nextFilter].click();
    },
    setQuery(nextQuery) {
      query = nextQuery;
      searchInput.value = nextQuery;
      applyVisibility();
    },
    snapshot() {
      const byCode: Record<IssueCode, number> = { ATTRIBUTE_NAME: 0, REFERENCE_DESTINATION: 0, CONTENT_DEGRADATION: 0 };
      for (const result of results) for (const issue of result.issues) byCode[issue.code] += 1;
      return {
        profile,
        total: results.length,
        accepted: results.filter((result) => result.verdict === 'accepted').length,
        rejected: results.filter((result) => result.verdict === 'rejected').length,
        byCode,
        readyAtMs: readyAtMs,
        paintedAtMs: paintedAtMs,
        fingerprint: resultOrderFingerprint(results),
        cards: results.map((result) => ({
          id: result.id,
          verdict: result.verdict,
          issueCodes: Array.from(new Set(result.issues.map((issue) => issue.code))),
          issueCount: result.issues.length,
        })),
      };
    },
    getCardTree(id) {
      const card = cardList.querySelector<HTMLElement>(`[data-entry-id="${CSS.escape(id)}"]`);
      if (!card) throw new Error(`未找到条目卡片：${id}`);
      const headerLinks = Array.from(card.querySelectorAll<HTMLAnchorElement>('nav.reference-links a')).map((anchor) => ({
        role: anchor.dataset.linkRole ?? null,
        href: anchor.getAttribute('href'),
        text: anchor.textContent,
      }));
      const blocks = Array.from(card.querySelectorAll<HTMLElement>('[data-block-id]')).map((section) => ({
        id: section.dataset.blockId ?? '',
        role: section.dataset.blockRole ?? '',
        tree: readBlockTree(section),
      }));
      return { id, verdict: card.dataset.verdict as 'accepted' | 'rejected', headerLinks, blocks };
    },
    getDomProbe() {
      return probeDocument(cardList, entryScriptMutations);
    },
    benchmark() {
      return benchmarkEntries(entries);
    },
    getReport() {
      const stats = benchmarkEntries(entries);
      return {
        apiVersion: 1,
        profile,
        generatedAt: new Date(0).toISOString(),
        total: results.length,
        accepted: results.filter((result) => result.verdict === 'accepted').length,
        rejected: results.filter((result) => result.verdict === 'rejected').length,
        issueCounts: Object.fromEntries(
          (['ATTRIBUTE_NAME', 'REFERENCE_DESTINATION', 'CONTENT_DEGRADATION'] as IssueCode[]).map((code) => [
            code,
            results.reduce((count, result) => count + result.issues.filter((issue) => issue.code === code).length, 0),
          ]),
        ),
        fingerprint: resultOrderFingerprint(results),
        timingMs: {
          readyAt: readyAtMs,
          paintedAt: paintedAtMs,
          p95: stats.p95Ms,
          max: stats.maxMs,
        },
        cards: results.map((result) => ({
          id: result.id,
          verdict: result.verdict,
          issues: result.issues.map((issue) => ({
            code: issue.code,
            category: issue.category,
            message: issue.message,
            providerHint: issue.providerHint,
            location: issue.location,
          })),
        })),
      };
    },
  };

  window.__MATH_WORKBOOK__ = api;
  void loadProfile(profile).catch(() => undefined);
  return api;
}
