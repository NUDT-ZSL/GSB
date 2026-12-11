import "./styles.css";
import { createCorpus, SEARCH_KEYWORDS } from "./corpus";
import { collectTextIndex, escapeHTML, adjudicateMatch } from "./dom";
import { SearchVisibilityKernel } from "./kernel";
import type {
  AdjudicatedMatch,
  AuditExport,
  Corpus,
  SearchEntryResult,
  SearchResult,
  SearchRunMetric,
  StallSummary,
  VisibilityCategory,
} from "./model";

const CATEGORY_LABELS: Record<VisibilityCategory, string> = {
  "collapsed-ancestor": "折叠祖先隐藏",
  "overlay-occluded": "浮层遮挡",
  "style-hidden": "样式隐藏",
};

const LONG_STALL_MS = 300;

interface MemorySnapshot {
  jsHeapUsedBytes: number | null;
  jsHeapTotalBytes: number | null;
  jsHeapLimitBytes: number | null;
  crossOriginHeapBytes: number | null;
  crossOriginMeasurementError: string | null;
}

interface SearchCompletion {
  keyword: string;
  source: SearchRunMetric["source"];
  durationMs: number;
  result: SearchResult;
  stalled: boolean;
}

export interface ReviewKernelApi {
  version: string;
  search: (
    keyword: string,
    source?: SearchRunMetric["source"],
  ) => Promise<SearchCompletion>;
  benchmark: (iterations?: number) => Promise<{
    runs: SearchRunMetric[];
    p95Ms: number;
    maxMs: number;
  }>;
  setScale: (scale: 1 | 3) => Promise<SearchCompletion | null>;
  getEntries: () => Corpus["entries"];
  getResults: () => SearchResult | null;
  getMetrics: () => {
    searchCount: number;
    p95Ms: number;
    maxMs: number;
    runs: SearchRunMetric[];
  };
  getStallSummary: () => StallSummary | null;
  getMemorySnapshot: () => Promise<MemorySnapshot>;
  getAuditExport: () => AuditExport;
  validateRenderedTexts: () => ReturnType<
    SearchVisibilityKernel["validateRenderedTexts"]
  >;
  simulateStall: (durationMs?: number) => void;
  resetMetrics: () => void;
  openDiagnostics: () => void;
}

declare global {
  interface Window {
    __reviewKernel: ReviewKernelApi;
  }
}

function parseScale(): 1 | 3 {
  const params = new URLSearchParams(window.location.search);
  const raw = params.get("scale") ?? params.get("size") ?? params.get("entries");
  return raw === "3" || raw === "360" || Number(raw) >= 360 ? 3 : 1;
}

function percentile(values: number[], fraction: number): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(
    sorted.length - 1,
    Math.max(0, Math.ceil(fraction * sorted.length) - 1),
  );
  return sorted[index] ?? 0;
}

function formatMs(value: number): string {
  return `${value.toFixed(value >= 100 ? 0 : 1)} ms`;
}

function nextPaint(): Promise<void> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
  });
}

function busyWait(durationMs: number): void {
  const end = performance.now() + durationMs;
  while (performance.now() < end) {
    // Deliberate main-thread stall used only by the diagnostic control.
  }
}

function getPerformanceMemory(): {
  usedJSHeapSize: number;
  totalJSHeapSize: number;
  jsHeapSizeLimit: number;
} | null {
  const memory = (
    performance as Performance & {
      memory?: {
        usedJSHeapSize: number;
        totalJSHeapSize: number;
        jsHeapSizeLimit: number;
      };
    }
  ).memory;
  return memory ?? null;
}

function snippetFor(
  entryText: string,
  result: SearchEntryResult,
): string {
  const first = result.matches[0];
  if (!first) return "";
  const from = Math.max(0, first.start - 28);
  const to = Math.min(entryText.length, first.end + 48);
  const prefix = from > 0 ? "…" : "";
  const suffix = to < entryText.length ? "…" : "";
  return `${prefix}${escapeHTML(entryText.slice(from, first.start))}<mark class="snippet-hit hit-${first.status}" data-hit-status="${first.status}"${first.reason ? ` data-hit-reason="${first.reason}"` : ""}>${escapeHTML(entryText.slice(first.start, first.end))}</mark>${escapeHTML(entryText.slice(first.end, to))}${suffix}`;
}

function reasonLabel(category: VisibilityCategory | null): string {
  return category ? CATEGORY_LABELS[category] : "可见";
}

function statusLabel(match: AdjudicatedMatch): string {
  return match.status === "visible" ? "可见" : reasonLabel(match.reason);
}

function buildAppShell(root: HTMLElement): void {
  root.innerHTML = `
    <div class="app-shell" data-search-state="idle" data-scale="1">
      <header class="topbar">
        <div class="brand">
          <div class="brand-mark" aria-hidden="true">∑</div>
          <div>
            <h1>数学材料检索 · 可见性裁定</h1>
            <p>原文命中、真实浏览器布局与逐条不可见原因，在同一工作台内核对。</p>
          </div>
        </div>
        <div class="top-actions">
          <button class="button button-quiet" id="benchmark-button" type="button">运行基准</button>
          <button class="button button-quiet" id="diagnostics-button" type="button">
            停顿诊断
            <span class="attention-dot" id="stall-dot" hidden></span>
          </button>
        </div>
      </header>

      <main class="workspace">
        <section class="search-panel" aria-labelledby="search-heading">
          <form id="search-form" class="search-form" autocomplete="off">
            <div class="search-label-row">
              <label id="search-heading" for="search-input">检索关键词</label>
              <span class="mode-label">区分大小写：否 · 不重叠区间</span>
            </div>
            <div class="search-row">
              <input
                id="search-input"
                name="keyword"
                type="search"
                inputmode="search"
                placeholder="例如：函数、π、平行"
                aria-describedby="search-help"
              />
              <button class="button button-primary" id="search-submit" type="submit">检索</button>
            </div>
            <p class="search-help" id="search-help">输入后自动更新；按 Enter 立即提交。裁定会在当前 Chromium 布局中重新执行。</p>
            <div class="keyword-chips" id="keyword-chips" aria-label="常用关键词"></div>
          </form>

          <div class="control-row">
            <div class="scale-control" role="group" aria-label="条目规模">
              <button type="button" class="scale-button" data-scale-button="1">120 条</button>
              <button type="button" class="scale-button" data-scale-button="3">360 条</button>
            </div>
            <div class="search-state" id="search-state" aria-live="polite">
              <span class="state-light"></span>
              <span id="search-state-label">等待检索</span>
            </div>
          </div>

          <section class="metrics" aria-label="性能摘要">
            <div class="metric">
              <span class="metric-label">检索 P95</span>
              <strong id="metric-p95">—</strong>
              <span class="metric-tail" id="metric-count">0 次</span>
            </div>
            <div class="metric">
              <span class="metric-label">最长响应</span>
              <strong id="metric-max">—</strong>
              <span class="metric-tail">提交至结果上屏</span>
            </div>
            <div class="metric">
              <span class="metric-label">页面 JS 堆</span>
              <strong id="metric-heap">—</strong>
              <span class="metric-tail">进程 RSS 由验收脚本输出</span>
            </div>
          </section>

          <div class="result-heading">
            <div>
              <h2>命中条目</h2>
              <p id="result-summary">输入关键词后开始核对。</p>
            </div>
            <button class="button button-link" id="export-button" type="button" disabled>导出裁定 JSON</button>
          </div>
          <div class="legend" aria-label="状态图例">
            <span><i class="legend-dot legend-visible"></i>可见命中</span>
            <span><i class="legend-dot legend-collapsed"></i>折叠</span>
            <span><i class="legend-dot legend-overlay"></i>浮层</span>
            <span><i class="legend-dot legend-style"></i>样式</span>
          </div>
          <div class="result-list" id="result-list" aria-live="polite"></div>
        </section>

        <section class="reader-panel" aria-labelledby="reader-title">
          <header class="reader-header">
            <div>
              <span class="eyebrow">承载语境</span>
              <h2 id="reader-title">选择一条命中条目</h2>
              <p id="reader-subtitle">右侧保留原页面结构，只标记本次命中的文字。</p>
            </div>
            <div class="reader-status" id="reader-status"></div>
          </header>
          <div class="reader-layout">
            <div class="reader-scroll" id="reader-scroll">
              <div class="reader-placeholder">
                <div class="placeholder-glyph">∂</div>
                <p>从左侧选择条目，查看命中片段在折叠面板、浮层和样式语境中的真实状态。</p>
              </div>
            </div>
            <aside class="context-note" id="context-note" aria-live="polite">
              <h2>上屏核对说明</h2>
              <p class="note-empty">选择命中条目后，这里会逐条列出可见结论、原因类别和条目内位置。</p>
            </aside>
          </div>
        </section>
      </main>
    </div>

    <div class="stall-banner" id="stall-banner" hidden>
      <strong>检测到检索长停顿</strong>
      <span id="stall-banner-text"></span>
      <button type="button" class="button button-small" id="stall-banner-open">查看影响摘要</button>
    </div>

    <dialog class="diagnostics-dialog" id="diagnostics-dialog">
      <div class="dialog-head">
        <div>
          <span class="eyebrow">发布前诊断</span>
          <h2>长停顿影响摘要</h2>
        </div>
        <button class="icon-button" id="dialog-close" type="button" aria-label="关闭">×</button>
      </div>
      <p class="dialog-copy">摘要包含涉及的关键词、扫描条目范围、命中条目和发布判断，可在页面交互中复制或下载。</p>
      <pre class="diagnostics-json" id="diagnostics-json"></pre>
      <div class="dialog-actions">
        <button class="button button-primary" id="copy-diagnostics" type="button">复制摘要</button>
        <button class="button button-quiet" id="download-diagnostics" type="button">下载 JSON</button>
        <button class="button button-danger" id="simulate-stall" type="button">下次检索注入 360 ms 停顿</button>
      </div>
      <p class="dialog-footnote">注入按钮用于在验收环境中复现长停顿摘要，不会改变正常检索路径的阈值判定。</p>
    </dialog>

    <div class="audit-stage" id="audit-stage" aria-hidden="true"></div>
  `;
}

export function mountApp(root: HTMLElement): void {
  buildAppShell(root);

  const app = root.querySelector<HTMLElement>(".app-shell")!;
  const searchForm = root.querySelector<HTMLFormElement>("#search-form")!;
  const searchInput = root.querySelector<HTMLInputElement>("#search-input")!;
  const searchState = root.querySelector<HTMLElement>("#search-state")!;
  const searchStateLabel =
    root.querySelector<HTMLElement>("#search-state-label")!;
  const searchSubmit = root.querySelector<HTMLButtonElement>("#search-submit")!;
  const resultList = root.querySelector<HTMLElement>("#result-list")!;
  const resultSummary = root.querySelector<HTMLElement>("#result-summary")!;
  const readerTitle = root.querySelector<HTMLElement>("#reader-title")!;
  const readerSubtitle = root.querySelector<HTMLElement>("#reader-subtitle")!;
  const readerStatus = root.querySelector<HTMLElement>("#reader-status")!;
  const readerScroll = root.querySelector<HTMLElement>("#reader-scroll")!;
  const contextNote = root.querySelector<HTMLElement>("#context-note")!;
  const keywordChips = root.querySelector<HTMLElement>("#keyword-chips")!;
  const metricP95 = root.querySelector<HTMLElement>("#metric-p95")!;
  const metricMax = root.querySelector<HTMLElement>("#metric-max")!;
  const metricCount = root.querySelector<HTMLElement>("#metric-count")!;
  const metricHeap = root.querySelector<HTMLElement>("#metric-heap")!;
  const exportButton = root.querySelector<HTMLButtonElement>("#export-button")!;
  const benchmarkButton =
    root.querySelector<HTMLButtonElement>("#benchmark-button")!;
  const diagnosticsButton =
    root.querySelector<HTMLButtonElement>("#diagnostics-button")!;
  const stallDot = root.querySelector<HTMLElement>("#stall-dot")!;
  const stallBanner = root.querySelector<HTMLElement>("#stall-banner")!;
  const stallBannerText =
    root.querySelector<HTMLElement>("#stall-banner-text")!;
  const stallBannerOpen =
    root.querySelector<HTMLButtonElement>("#stall-banner-open")!;
  const diagnosticsDialog =
    root.querySelector<HTMLDialogElement>("#diagnostics-dialog")!;
  const diagnosticsJson =
    root.querySelector<HTMLElement>("#diagnostics-json")!;
  const dialogClose = root.querySelector<HTMLButtonElement>("#dialog-close")!;
  const copyDiagnostics =
    root.querySelector<HTMLButtonElement>("#copy-diagnostics")!;
  const downloadDiagnostics =
    root.querySelector<HTMLButtonElement>("#download-diagnostics")!;
  const simulateStall =
    root.querySelector<HTMLButtonElement>("#simulate-stall")!;
  const auditStage = root.querySelector<HTMLElement>("#audit-stage")!;

  if (
    !app ||
    !searchForm ||
    !searchInput ||
    !searchState ||
    !searchStateLabel ||
    !searchSubmit ||
    !resultList ||
    !resultSummary ||
    !readerTitle ||
    !readerSubtitle ||
    !readerStatus ||
    !readerScroll ||
    !contextNote ||
    !keywordChips ||
    !metricP95 ||
    !metricMax ||
    !metricCount ||
    !metricHeap ||
    !exportButton ||
    !benchmarkButton ||
    !diagnosticsButton ||
    !stallDot ||
    !stallBanner ||
    !stallBannerText ||
    !stallBannerOpen ||
    !diagnosticsDialog ||
    !diagnosticsJson ||
    !dialogClose ||
    !copyDiagnostics ||
    !downloadDiagnostics ||
    !simulateStall ||
    !auditStage
  ) {
    throw new Error("Unable to mount the search review interface");
  }

  const params = new URLSearchParams(window.location.search);
  let scale = parseScale();
  let corpus = createCorpus(scale);
  const kernel = new SearchVisibilityKernel(corpus, auditStage);
  let currentResult: SearchResult | null = null;
  let selectedHitId: string | null = null;
  let searchSequence = 0;
  let activeSearchToken = 0;
  let debounceTimer = 0;
  let simulatedStallMs = params.get("stall") === "1" ? 360 : 0;
  let stallSummary: StallSummary | null = null;
  let diagnosticsArmed = false;
  let diagnosticsArmedAt = Number.POSITIVE_INFINITY;
  let lastSearchWindow: {
    start: number;
    end: number;
    keyword: string;
    result: SearchResult | null;
  } | null = null;
  const runs: SearchRunMetric[] = [];
  const longTasks: Array<{ startTime: number; duration: number }> = [];

  function setSearchState(
    state: "idle" | "loading" | "complete" | "error",
    label: string,
  ): void {
    app.dataset.searchState = state;
    document.body.dataset.searchState = state;
    searchState.dataset.state = state;
    searchStateLabel.textContent = label;
    searchSubmit.disabled = state === "loading";
    searchState.classList.toggle("is-loading", state === "loading");
  }

  function setScaleButtons(): void {
    app.dataset.scale = String(scale);
    for (const button of root.querySelectorAll<HTMLButtonElement>(
      "[data-scale-button]",
    )) {
      button.setAttribute(
        "aria-pressed",
        String(Number(button.dataset.scaleButton) === scale),
      );
    }
  }

  function renderKeywordChips(): void {
    keywordChips.innerHTML = SEARCH_KEYWORDS.map(
      (keyword) =>
        `<button type="button" class="keyword-chip" data-keyword="${escapeHTML(keyword)}">${escapeHTML(keyword)}</button>`,
    ).join("");
    for (const chip of keywordChips.querySelectorAll<HTMLButtonElement>(
      "[data-keyword]",
    )) {
      chip.addEventListener("click", () => {
        const keyword = chip.dataset.keyword ?? "";
        searchInput.value = keyword;
        void runSearch(keyword, "submit");
      });
    }
  }

  function updateMetrics(): void {
    const values = runs.map((run) => run.durationMs);
    const p95 = percentile(values, 0.95);
    const max = values.length > 0 ? Math.max(...values) : 0;
    metricP95.textContent = values.length > 0 ? formatMs(p95) : "—";
    metricMax.textContent = values.length > 0 ? formatMs(max) : "—";
    metricCount.textContent = `${values.length} 次`;
    const memory = getPerformanceMemory();
    metricHeap.textContent = memory
      ? `${(memory.usedJSHeapSize / 1024 / 1024).toFixed(1)} MiB`
      : "不可用";
  }

  function updateScaleUi(): void {
    setScaleButtons();
    updateMetrics();
    app.dataset.entryCount = String(corpus.entries.length);
  }

  function renderResults(result: SearchResult): void {
    currentResult = result;
    app.dataset.resultCount = String(result.hitEntryCount);
    app.dataset.matchCount = String(result.matchCount);
    app.dataset.visibleCount = String(result.visibleCount);
    app.dataset.invisibleCount = String(result.invisibleCount);
    app.dataset.currentKeyword = result.keyword;
    resultSummary.textContent =
      result.matchCount === 0
        ? `关键词「${result.keyword || "（空）"}」没有命中；已扫描 ${result.entriesScanned} 条。`
        : `${result.hitEntryCount} 条条目、${result.matchCount} 处命中；${result.visibleCount} 处可见，${result.invisibleCount} 处不可见。扫描范围 ${result.scannedRange.first}–${result.scannedRange.last}。`;
    exportButton.disabled = result.keyword.length === 0;
    resultList.replaceChildren();

    if (result.hitEntries.length === 0) {
      const empty = document.createElement("div");
      empty.className = "result-empty";
      empty.innerHTML = `<strong>没有命中条目</strong><span>可尝试上方常用关键词，或检查关键词是否包含额外空格。</span>`;
      resultList.append(empty);
      selectedHitId = null;
      renderReaderPlaceholder();
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const entryResult of result.hitEntries) {
      const entry = kernel.getEntryByKey(entryResult.entryKey);
      const card = document.createElement("article");
      card.className = "result-card";
      card.dataset.entryKey = entryResult.entryKey;
      card.dataset.visibleCount = String(entryResult.visibleCount);
      card.dataset.invisibleCount = String(entryResult.invisibleCount);
      card.dataset.status =
        entryResult.invisibleCount > 0 ? "mixed" : "visible";
      card.tabIndex = 0;
      card.setAttribute("role", "button");

      const matchRows = entryResult.matches
        .slice(0, 5)
        .map((match, index) => {
          const status = match.status === "visible" ? "visible" : "invisible";
          return `<li class="match-status ${status}" data-hit-id="${escapeHTML(match.id)}" data-hit-status="${status}"${match.reason ? ` data-hit-reason="${match.reason}"` : ""}><span class="match-index">${String(index + 1).padStart(2, "0")}</span><span class="match-range">${match.start}–${match.end}</span><span class="match-verdict">${escapeHTML(statusLabel(match))}</span></li>`;
        })
        .join("");
      const more =
        entryResult.matches.length > 5
          ? `<li class="match-more">另有 ${entryResult.matches.length - 5} 处命中</li>`
          : "";
      const duplicate = entryResult.duplicateId
        ? '<span class="badge badge-warn">重复编号</span>'
        : "";
      const edge = entryResult.edgeCase
        ? `<span class="badge">${escapeHTML(entryResult.edgeCase)}</span>`
        : "";
      card.innerHTML = `
        <div class="result-card-head">
          <div class="result-id">${escapeHTML(entryResult.sourceId)} · r${entryResult.revision}</div>
          <div class="result-badges">${edge}${duplicate}</div>
        </div>
        <h3>${escapeHTML(entryResult.title)}</h3>
        <p class="result-snippet">${entry ? snippetFor(entry.text, entryResult) : ""}</p>
        <div class="result-foot">
          <span class="result-counts"><strong>${entryResult.matches.length}</strong> 处命中 · <span class="visible-text">${entryResult.visibleCount} 可见</span> · <span class="invisible-text">${entryResult.invisibleCount} 不可见</span></span>
          <span class="result-open">核对语境 ↗</span>
        </div>
        <ul class="match-status-list">${matchRows}${more}</ul>
      `;
      fragment.append(card);
    }
    resultList.append(fragment);

    for (const card of resultList.querySelectorAll<HTMLElement>(
      "[data-entry-key]",
    )) {
      const activate = (): void => {
        const key = card.dataset.entryKey;
        if (key) selectEntry(key);
      };
      card.addEventListener("click", activate);
      card.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          activate();
        }
      });
    }

    const first = result.hitEntries[0];
    if (first) selectEntry(first.entryKey);
    else renderReaderPlaceholder();
  }

  function renderReaderPlaceholder(): void {
    readerTitle.textContent = "选择一条命中条目";
    readerSubtitle.textContent =
      "右侧保留原页面结构，只标记本次命中的文字。";
    readerStatus.innerHTML = "";
    readerScroll.innerHTML =
      '<div class="reader-placeholder"><div class="placeholder-glyph">∂</div><p>从左侧选择条目，查看命中片段在折叠面板、浮层和样式语境中的真实状态。</p></div>';
    contextNote.innerHTML =
      '<h2>上屏核对说明</h2><p class="note-empty">选择命中条目后，这里会逐条列出可见结论、原因类别和条目内位置。</p>';
  }

  function selectEntry(entryKey: string, hitId?: string): void {
    if (!currentResult) return;
    const entryResult = currentResult.hitEntries.find(
      (item) => item.entryKey === entryKey,
    );
    const entry = kernel.getEntryByKey(entryKey);
    if (!entryResult || !entry) return;
    selectedHitId = hitId ?? entryResult.matches[0]?.id ?? null;

    for (const card of resultList.querySelectorAll<HTMLElement>(
      "[data-entry-key]",
    )) {
      const selected = card.dataset.entryKey === entryKey;
      card.classList.toggle("is-selected", selected);
      card.setAttribute("aria-current", selected ? "true" : "false");
    }

    readerTitle.textContent = `${entry.sourceId} · ${entry.title}`;
    readerSubtitle.textContent = `${entry.edgeCase ? `边界形态：${entry.edgeCase} · ` : ""}${entry.text.length} 字符 · ${entryResult.matches.length} 处命中`;
    readerStatus.innerHTML = `<span class="status-pill status-visible">${entryResult.visibleCount} 可见</span><span class="status-pill status-invisible">${entryResult.invisibleCount} 不可见</span>`;
    readerScroll.innerHTML = kernel.renderEntryWithHitStatus(
      entry,
      entryResult.matches,
    );
    renderContextNote(entryResult);
    verifyReaderLayout(entryResult);

    requestAnimationFrame(() => {
      scrollToSelectedHit();
    });
  }

  function renderContextNote(entryResult: SearchEntryResult): void {
    const rows = entryResult.matches
      .map((match, index) => {
        const statusClass =
          match.status === "visible" ? "visible" : "invisible";
        const category = match.reason
          ? `<span class="reason-tag reason-${match.reason}">${CATEGORY_LABELS[match.reason]}</span>`
          : '<span class="reason-tag reason-visible">可见</span>';
        return `<li class="note-row note-${statusClass}${match.id === selectedHitId ? " is-active" : ""}" data-hit-id="${escapeHTML(match.id)}" data-hit-status="${match.status}"${match.reason ? ` data-hit-reason="${match.reason}"` : ""}>
          <button type="button" class="note-row-head" data-focus-hit="${escapeHTML(match.id)}">
            <span class="note-number">${String(index + 1).padStart(2, "0")}</span>
            <span class="note-verdict">${statusLabel(match)}</span>
            ${category}
            <span class="note-jump">定位</span>
          </button>
          <div class="note-position">字符 ${match.start}–${match.end} · ${escapeHTML(match.location.section)} · ${escapeHTML(match.location.blockLabel)} · 块内偏移 ${match.location.offsetInBlock}</div>
          <div class="note-evidence">${escapeHTML(match.evidence)}</div>
        </li>`;
      })
      .join("");
    contextNote.innerHTML = `<div class="note-header"><div><span class="eyebrow">逐条裁定</span><h2>上屏核对说明</h2></div><span class="note-total">${entryResult.matches.length} 处</span></div>
      <p class="note-summary">${entryResult.invisibleCount === 0 ? "本条目所有命中文字均通过布局、折叠、样式与遮挡检查。" : `本条目有 ${entryResult.invisibleCount} 处命中不可见；无需整批重排，按下列位置修复即可。`}</p>
      <ol class="note-list">${rows}</ol>`;
    for (const button of contextNote.querySelectorAll<HTMLButtonElement>(
      "[data-focus-hit]",
    )) {
      button.addEventListener("click", () => {
        const hitId = button.dataset.focusHit;
        if (hitId) {
          selectedHitId = hitId;
          for (const row of contextNote.querySelectorAll<HTMLElement>(
            ".note-row",
          )) {
            row.classList.toggle("is-active", row.dataset.hitId === hitId);
          }
          scrollToSelectedHit();
        }
      });
    }
  }

  function verifyReaderLayout(entryResult: SearchEntryResult): void {
    const content = readerScroll.querySelector<HTMLElement>(
      "[data-entry-content]",
    );
    if (!content) return;
    const index = collectTextIndex(content);
    const mismatches: string[] = [];
    for (const match of entryResult.matches) {
      const verdict = adjudicateMatch(content, match, index);
      if (verdict.visible !== (match.status === "visible")) {
        mismatches.push(`${match.id}: 列表=${match.status}, 语境=${verdict.visible ? "visible" : "invisible"}`);
      }
    }
    if (mismatches.length > 0) {
      const warning = document.createElement("div");
      warning.className = "layout-warning";
      warning.textContent = `同一构建出现 ${mismatches.length} 处列表与右侧语境裁定差异，请勿发布。`;
      contextNote.prepend(warning);
    }
  }

  function scrollToSelectedHit(): void {
    if (!selectedHitId) return;
    const marker = readerScroll.querySelector<HTMLElement>(
      `[data-hit-id="${CSS.escape(selectedHitId)}"]`,
    );
    if (marker && marker.getClientRects().length > 0) {
      marker.scrollIntoView({ block: "center", inline: "nearest" });
      return;
    }
    const rowMatch = currentResult?.hitEntries
      .flatMap((entry) => entry.matches)
      .find((match) => match.id === selectedHitId);
    if (!rowMatch) return;
    const block = readerScroll.querySelector<HTMLElement>(
      `[data-block-id="${CSS.escape(rowMatch.location.blockId)}"]`,
    );
    const section = block?.closest<HTMLElement>("[data-section-label]");
    (section ?? block)?.scrollIntoView({ block: "center", inline: "nearest" });
  }

  function captureStall(
    trigger: StallSummary["trigger"],
    durationMs: number,
    keyword: string,
    result: SearchResult | null,
  ): StallSummary {
    const first = corpus.entries[0]?.sourceId ?? "";
    const last = corpus.entries[corpus.entries.length - 1]?.sourceId ?? "";
    const summary: StallSummary = {
      id: `stall-${Date.now()}-${Math.round(durationMs)}`,
      detectedAt: new Date().toISOString(),
      thresholdMs: LONG_STALL_MS,
      durationMs: Math.round(durationMs * 10) / 10,
      trigger,
      keywords: [keyword || searchInput.value],
      entryRange: {
        first,
        last,
        count: corpus.entries.length,
      },
      affectedEntryIds:
        result?.hitEntries.map((entry) => entry.entryKey) ?? [],
      releaseDecision: "hold-for-review",
      note: `关键词「${keyword || searchInput.value}」的检索更新耗时 ${Math.round(durationMs)} ms，超过 ${LONG_STALL_MS} ms 阈值；请先核对受影响的命中条目，再决定是否发布本批材料。`,
    };
    stallSummary = summary;
    stallDot.hidden = false;
    stallBanner.hidden = false;
    stallBannerText.textContent = `关键词「${summary.keywords[0]}」涉及 ${summary.entryRange.first}–${summary.entryRange.last} 共 ${summary.entryRange.count} 条，发布状态：暂缓。`;
    renderDiagnostics();
    return summary;
  }

  function recordRun(
    keyword: string,
    source: SearchRunMetric["source"],
    startedAt: number,
    completedAt: number,
    result: SearchResult,
    stalled: boolean,
    phases: SearchRunMetric["phases"],
  ): SearchRunMetric {
    const metric: SearchRunMetric = {
      sequence: ++searchSequence,
      keyword,
      source,
      startedAt,
      completedAt,
      durationMs: completedAt - startedAt,
      hitEntryCount: result.hitEntryCount,
      matchCount: result.matchCount,
      stalled,
      phases,
    };
    runs.push(metric);
    updateMetrics();
    return metric;
  }

  async function runSearch(
    keyword: string,
    source: SearchRunMetric["source"] = "submit",
  ): Promise<SearchCompletion> {
    if (source !== "initial" && !diagnosticsArmed) {
      diagnosticsArmed = true;
      diagnosticsArmedAt = performance.now();
    }
    const token = ++activeSearchToken;
    const startedAt = performance.now();
    const searchWindow = {
      start: startedAt,
      end: Number.POSITIVE_INFINITY,
      keyword,
      result: null as SearchResult | null,
    };
    lastSearchWindow = searchWindow;
    setSearchState(
      "loading",
      keyword ? `正在核对「${keyword}」` : "正在清空结果",
    );
    await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
    if (token !== activeSearchToken) {
      return {
        keyword,
        source,
        durationMs: 0,
        result: currentResult ?? emptyResult(keyword),
        stalled: false,
      };
    }

    const stallForThisRun = source === "initial" ? 0 : simulatedStallMs;
    if (source !== "initial") simulatedStallMs = 0;
    if (stallForThisRun > 0) {
      busyWait(stallForThisRun);
    }

    const kernelStartedAt = performance.now();
    const result = kernel.search(keyword);
    const kernelEndedAt = performance.now();
    renderResults(result);
    const renderEndedAt = performance.now();
    await nextPaint();
    const paintEndedAt = performance.now();
    if (token !== activeSearchToken) {
      return {
        keyword,
        source,
        durationMs: performance.now() - startedAt,
        result,
        stalled: stallForThisRun > 0,
      };
    }

    const completedAt = performance.now();
    searchWindow.end = completedAt;
    searchWindow.result = result;
    const durationMs = completedAt - startedAt;
    const stalled =
      source !== "initial" &&
      (stallForThisRun > 0 || durationMs >= LONG_STALL_MS);
    if (source !== "initial") {
      if (stallForThisRun > 0) {
        captureStall("simulated", stallForThisRun, keyword, result);
      } else if (durationMs >= LONG_STALL_MS) {
        captureStall("search", durationMs, keyword, result);
      }
      recordRun(
        keyword,
        source,
        startedAt,
        completedAt,
        result,
        stalled,
        {
          scanAndAdjudicateMs: kernelEndedAt - kernelStartedAt,
          resultRenderMs: renderEndedAt - kernelEndedAt,
          paintWaitMs: paintEndedAt - renderEndedAt,
        },
      );
    }
    setSearchState(
      "complete",
      result.matchCount > 0
        ? `核对完成 · ${result.matchCount} 处命中`
        : "核对完成 · 无命中",
    );
    const completion: SearchCompletion = {
      keyword,
      source,
      durationMs,
      result,
      stalled,
    };
    window.dispatchEvent(
      new CustomEvent<SearchCompletion>("reviewkernel:search-complete", {
        detail: completion,
      }),
    );
    return completion;
  }

  function emptyResult(keyword: string): SearchResult {
    return {
      keyword,
      normalizedKeyword: keyword.toLocaleLowerCase("en-US"),
      mode: "case-insensitive-non-overlapping",
      entriesScanned: corpus.entries.length,
      scannedRange: {
        first: corpus.entries[0]?.sourceId ?? "",
        last: corpus.entries[corpus.entries.length - 1]?.sourceId ?? "",
        count: corpus.entries.length,
      },
      hitEntries: [],
      hitEntryCount: 0,
      matchCount: 0,
      visibleCount: 0,
      invisibleCount: 0,
      reasonCounts: {
        "collapsed-ancestor": 0,
        "overlay-occluded": 0,
        "style-hidden": 0,
      },
    };
  }

  function getMetrics(): {
    searchCount: number;
    p95Ms: number;
    maxMs: number;
    runs: SearchRunMetric[];
  } {
    const values = runs.map((run) => run.durationMs);
    return {
      searchCount: values.length,
      p95Ms: percentile(values, 0.95),
      maxMs: values.length > 0 ? Math.max(...values) : 0,
      runs: runs.map((run) => ({ ...run })),
    };
  }

  async function getMemorySnapshot(): Promise<MemorySnapshot> {
    const memory = getPerformanceMemory();
    let crossOriginHeapBytes: number | null = null;
    let crossOriginMeasurementError: string | null = null;
    const measure = (
      performance as Performance & {
        measureUserAgentSpecificMemory?: () => Promise<{ bytes: number }>;
      }
    ).measureUserAgentSpecificMemory;
    if (measure) {
      try {
        const result = await measure.call(performance);
        crossOriginHeapBytes = result.bytes;
      } catch (error) {
        crossOriginMeasurementError =
          error instanceof Error ? error.message : String(error);
      }
    }
    return {
      jsHeapUsedBytes: memory?.usedJSHeapSize ?? null,
      jsHeapTotalBytes: memory?.totalJSHeapSize ?? null,
      jsHeapLimitBytes: memory?.jsHeapSizeLimit ?? null,
      crossOriginHeapBytes,
      crossOriginMeasurementError,
    };
  }

  async function buildAuditExport(): Promise<AuditExport> {
    const memory = await getMemorySnapshot();
    const metrics = getMetrics();
    return {
      generatedAt: new Date().toISOString(),
      corpusVersion: corpus.version,
      scale,
      keyword: currentResult?.keyword ?? searchInput.value,
      result: currentResult ?? emptyResult(searchInput.value),
      metrics: {
        searchCount: metrics.searchCount,
        p95Ms: metrics.p95Ms,
        maxMs: metrics.maxMs,
        jsHeapUsedBytes: memory.jsHeapUsedBytes,
        jsHeapLimitBytes: memory.jsHeapLimitBytes,
      },
      stallSummary,
    };
  }

  function renderDiagnostics(): void {
    const exportData = {
      generatedAt: new Date().toISOString(),
      corpusVersion: corpus.version,
      scale,
      stallSummary,
      recentLongTasks: longTasks.slice(-10),
      latestSearch: currentResult
        ? {
            keyword: currentResult.keyword,
            hitEntryCount: currentResult.hitEntryCount,
            matchCount: currentResult.matchCount,
            scannedRange: currentResult.scannedRange,
          }
        : null,
    };
    diagnosticsJson.textContent = JSON.stringify(exportData, null, 2);
  }

  function downloadJSON(filename: string, data: unknown): void {
    const blob = new Blob([JSON.stringify(data, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    anchor.click();
    URL.revokeObjectURL(url);
  }

  function openDiagnostics(): void {
    renderDiagnostics();
    diagnosticsDialog.showModal();
  }

  function runBenchmark(iterations = 24): Promise<{
    runs: SearchRunMetric[];
    p95Ms: number;
    maxMs: number;
  }> {
    const selectedKeywords = corpus.keywords;
    const startIndex = runs.length;
    benchmarkButton.disabled = true;
    benchmarkButton.textContent = "基准运行中…";
    const loop = async (): Promise<{
      runs: SearchRunMetric[];
      p95Ms: number;
      maxMs: number;
    }> => {
      for (let index = 0; index < iterations; index += 1) {
        const keyword =
          selectedKeywords[index % selectedKeywords.length] ?? "函数";
        searchInput.value = keyword;
        await runSearch(keyword, "benchmark");
      }
      const selectedRuns = runs.slice(startIndex);
      const values = selectedRuns.map((run) => run.durationMs);
      return {
        runs: selectedRuns,
        p95Ms: percentile(values, 0.95),
        maxMs: values.length > 0 ? Math.max(...values) : 0,
      };
    };
    return loop().finally(() => {
      benchmarkButton.disabled = false;
      benchmarkButton.textContent = "运行基准";
      updateMetrics();
    });
  }

  async function switchScale(nextScale: 1 | 3): Promise<SearchCompletion | null> {
    if (nextScale === scale) {
      const keyword = searchInput.value;
      return keyword ? runSearch(keyword, "submit") : null;
    }
    activeSearchToken += 1;
    scale = nextScale;
    corpus = createCorpus(scale);
    kernel.replaceCorpus(corpus);
    currentResult = null;
    selectedHitId = null;
    updateScaleUi();
    const keyword = searchInput.value || "函数";
    searchInput.value = keyword;
    return runSearch(keyword, "submit");
  }

  searchForm.addEventListener("submit", (event) => {
    event.preventDefault();
    window.clearTimeout(debounceTimer);
    void runSearch(searchInput.value, "submit");
  });

  searchInput.addEventListener("input", () => {
    window.clearTimeout(debounceTimer);
    debounceTimer = window.setTimeout(() => {
      void runSearch(searchInput.value, "debounce");
    }, 140);
  });

  for (const scaleButton of root.querySelectorAll<HTMLButtonElement>(
    "[data-scale-button]",
  )) {
    scaleButton.addEventListener("click", () => {
      const next = Number(scaleButton.dataset.scaleButton) === 3 ? 3 : 1;
      void switchScale(next);
    });
  }

  exportButton.addEventListener("click", () => {
    void buildAuditExport().then((data) => {
      downloadJSON(
        `math-search-audit-${data.keyword}-${data.scale}x.json`,
        data,
      );
    });
  });

  benchmarkButton.addEventListener("click", () => {
    void runBenchmark();
  });
  diagnosticsButton.addEventListener("click", openDiagnostics);
  stallBannerOpen.addEventListener("click", openDiagnostics);
  dialogClose.addEventListener("click", () => diagnosticsDialog.close());
  diagnosticsDialog.addEventListener("click", (event) => {
    if (event.target === diagnosticsDialog) diagnosticsDialog.close();
  });
  copyDiagnostics.addEventListener("click", () => {
    void navigator.clipboard
      .writeText(diagnosticsJson.textContent ?? "")
      .then(() => {
        copyDiagnostics.textContent = "已复制";
        window.setTimeout(() => {
          copyDiagnostics.textContent = "复制摘要";
        }, 1200);
      });
  });
  downloadDiagnostics.addEventListener("click", () => {
    downloadJSON(
      `math-search-stall-${Date.now()}.json`,
      {
        corpusVersion: corpus.version,
        scale,
        stallSummary,
        longTasks,
      },
    );
  });
  simulateStall.addEventListener("click", () => {
    simulatedStallMs = 360;
    diagnosticsDialog.close();
    void runSearch(searchInput.value, "submit");
  });

  try {
    const observer = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (entry.duration < LONG_STALL_MS) continue;
        longTasks.push({
          startTime: Math.round(entry.startTime * 10) / 10,
          duration: Math.round(entry.duration * 10) / 10,
        });
        if (
          diagnosticsArmed &&
          entry.startTime >= diagnosticsArmedAt &&
          lastSearchWindow !== null &&
          entry.startTime >= lastSearchWindow.start - 8 &&
          entry.startTime <= lastSearchWindow.end + 40 &&
          !stallSummary
        ) {
          captureStall(
            "long-task",
            entry.duration,
            lastSearchWindow.keyword,
            lastSearchWindow.result,
          );
        }
      }
    });
    observer.observe({ entryTypes: ["longtask"] });
  } catch {
    // The long-task API is Chromium-only; direct search duration remains available.
  }

  const requestedScale = parseScale();
  scale = requestedScale;
  if (requestedScale !== 1) {
    corpus = createCorpus(scale);
    kernel.replaceCorpus(corpus);
  }
  updateScaleUi();
  renderKeywordChips();
  renderDiagnostics();

  const initialKeyword = params.get("q") ?? "函数";
  searchInput.value = initialKeyword;
  document.documentElement.dataset.ready = "true";
  window.__reviewKernel = {
    version: "1.0.0",
    search: (keyword, source = "api") => runSearch(keyword, source),
    benchmark: (iterations = 24) => runBenchmark(iterations),
    setScale: switchScale,
    getEntries: () => corpus.entries,
    getResults: () => currentResult,
    getMetrics,
    getStallSummary: () => stallSummary,
    getMemorySnapshot,
    getAuditExport: () =>
      ({
        generatedAt: new Date().toISOString(),
        corpusVersion: corpus.version,
        scale,
        keyword: currentResult?.keyword ?? searchInput.value,
        result: currentResult ?? emptyResult(searchInput.value),
        metrics: {
          searchCount: getMetrics().searchCount,
          p95Ms: getMetrics().p95Ms,
          maxMs: getMetrics().maxMs,
          jsHeapUsedBytes: getPerformanceMemory()?.usedJSHeapSize ?? null,
          jsHeapLimitBytes: getPerformanceMemory()?.jsHeapSizeLimit ?? null,
        },
        stallSummary,
      }) satisfies AuditExport,
    validateRenderedTexts: () => kernel.validateRenderedTexts(),
    simulateStall: (durationMs = 360) => {
      simulatedStallMs = Math.max(LONG_STALL_MS + 1, durationMs);
    },
    resetMetrics: () => {
      runs.length = 0;
      updateMetrics();
    },
    openDiagnostics,
  };

  void document.fonts.ready.then(() => runSearch(initialKeyword, "initial"));
}
