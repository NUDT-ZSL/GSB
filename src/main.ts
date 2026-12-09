import "./styles.css";
import { BUILD_INFO } from "./build-info.generated";
import { ObservationBuffer } from "./observation";
import {
  escapeHtml,
  mountDotMatrix,
  renderMatrixHtml,
  verifyMatrix,
  type DotMatrixView,
} from "./braille-view";
import { masksToBraille, waitForNextFrames } from "./braille-codec";
import { ImeController } from "./ime-controller";
import { runImeSequence } from "./ime-replay";
import type {
  BatchIndex,
  BrailleAppApi,
  BrailleEntry,
  FirstCorrectMarker,
  GeometrySnapshot,
  ReadyState,
} from "./types";

declare global {
  interface Window {
    __BRAILLE_APP__?: BrailleAppApi;
    __BRAILLE_FIRST__?: FirstCorrectMarker | null;
  }
}

const PREVIEW_CELL_COUNT = 12;
const appRoot = document.getElementById("app");
if (!appRoot) throw new Error("missing #app root");
const rootElement: HTMLElement = appRoot;

const observation = new ObservationBuffer();
let firstContentfulPaintMs: number | null = null;
let resolveFirstContentfulPaint: (value: number) => void = () => {};
const firstContentfulPaintReady = new Promise<number>((resolve) => {
  resolveFirstContentfulPaint = resolve;
});
try {
  const paintObserver = new PerformanceObserver((list) => {
    for (const entry of list.getEntries()) {
      if (entry.name === "first-contentful-paint") {
        firstContentfulPaintMs = entry.startTime;
        resolveFirstContentfulPaint(entry.startTime);
      }
    }
  });
  paintObserver.observe({ type: "paint", buffered: true });
} catch {
  // 旧浏览器可在标记时回退到 Performance Timing 缓冲。
}
const entryById = new Map<string, BrailleEntry>();
const readyState: ReadyState = {
  ready: false,
  totalEntries: 0,
  renderedEntries: 0,
  chunksLoaded: 0,
  chunksTotal: 0,
  activeRowId: null,
  error: null,
};

let batch: BatchIndex | null = null;
let previewView: DotMatrixView | null = null;
let imeController: ImeController | null = null;
let paginationLoaded = false;
let firstMarker: FirstCorrectMarker | null = null;

function stateLabel(state: BrailleEntry["proofState"]): string {
  if (state === "reviewing") return "校中";
  if (state === "checked") return "已校";
  return "待校";
}

function renderShell(currentBatch: BatchIndex): void {
  rootElement.innerHTML = `
    <div class="app-shell" id="app-shell" data-build-id="${escapeHtml(BUILD_INFO.buildId)}">
      <header class="topbar">
        <div class="brand">
          <div class="brand-mark" aria-hidden="true">⠿</div>
          <div class="brand-text">
            <h1>盲文版面预览与逐格点校</h1>
            <p class="batch-meta">
              ${escapeHtml(currentBatch.batchId)} · ${escapeHtml(currentBatch.dataRevision)} ·
              构建 <code>${escapeHtml(BUILD_INFO.buildId)}</code> ·
              本批 ${currentBatch.entryCount} 行条目 / ${currentBatch.annotationCount} 条注音
            </p>
          </div>
        </div>
        <div class="top-status">
          <span class="status-pill" id="font-status" data-state="loading">盲文字体计时</span>
          <span class="status-pill" id="ready-badge">加载样例</span>
        </div>
      </header>

      <main class="workspace">
        <section class="card entries-card" aria-labelledby="entries-title">
          <div class="panel-head">
            <div>
              <h2 id="entries-title">本批盲文条目</h2>
              <p class="panel-sub" id="list-progress">首块条目已渲染后继续加载剩余分片</p>
            </div>
            <div class="row-count" id="row-count">0 / ${currentBatch.entryCount}</div>
          </div>
          <div id="entry-list" class="entry-list" role="list" aria-busy="true"></div>
          <div class="list-footer" id="chunk-status">数据分片与观测记录均为本地静态资源</div>
        </section>

        <aside class="review-column" aria-label="点校输入、点阵预览、图例与分页提示">
          <section class="card current-card">
            <div class="panel-head">
              <h2>当前点校行</h2>
              <span class="badge" id="active-row-badge">—</span>
            </div>
            <div id="active-row-content" class="active-row-content"></div>
            <label class="field-label" for="annotation-input">中文输入法逐格输入注音与点位符号</label>
            <input
              id="annotation-input"
              type="text"
              autocomplete="off"
              autocapitalize="off"
              spellcheck="false"
              aria-describedby="ime-status candidate-strip"
              placeholder="聚焦后回放本地 IME 组合、候选选择或取消序列"
            />
            <div id="candidate-strip" class="candidate-strip" aria-live="polite"></div>
            <div id="ime-status" class="ime-status" aria-live="polite">等待 IME 序列回放</div>
          </section>

          <section class="card preview-card" id="preview-card">
            <div class="panel-head">
              <h2>右侧点阵预览</h2>
              <span class="badge" id="preview-signature">固定格位</span>
            </div>
            <div id="live-dot-preview" class="dot-preview"></div>
            <div id="braille-readout" class="braille-readout" aria-label="当前盲文点位字符"></div>
          </section>

          <section class="card legend-card" id="legend-card">
            <div class="panel-head">
              <h2>字体与点阵图例</h2>
              <span class="badge">首屏必要资源</span>
            </div>
            <img
              id="dot-legend-img"
              src="/resources/legend/dot-matrix-legend.svg"
              width="320"
              height="190"
              alt="六点盲文点位与明暗圆点图例：左列一、二、三，右列四、五、六"
              decoding="sync"
            />
            <div class="font-legend">
              <span class="braille-sample" aria-hidden="true">⠁⠃⠉⠙⠑⠋⠛</span>
              <span>
                <code>BrailleProof</code> WOFF2 子集覆盖 U+2800–U+283F；
                CSS 固定点阵不等待字体，字体迟到也不重建整页。
              </span>
            </div>
            <button id="btn-pagination-legend" type="button" class="lazy-button" aria-expanded="false" aria-controls="pagination-legend-slot">
              展开分页图例（仅此刻发起懒加载）
            </button>
            <div id="pagination-legend-slot" class="pagination-legend-slot" hidden></div>
          </section>

          <section class="card pager-card" id="pager-card">
            <div class="panel-head">
              <h2>分页提示</h2>
              <span class="badge" id="page-badge">—</span>
            </div>
            <p id="pagination-hint" class="pagination-hint">等待分页信息</p>
          </section>
        </aside>
      </main>

      <footer class="statusbar">
        <span id="footer-metrics">CLS 与逐事件观测缓冲已启用，记录有界</span>
        <span>${escapeHtml(BUILD_INFO.buildId)}</span>
      </footer>
    </div>
  `;
}

function renderEntryRowHtml(entry: BrailleEntry, rowIndex: number, activeId: string): string {
  const activeClass = entry.id === activeId ? " is-active" : "";
  return `
    <article class="entry-row${activeClass}" role="listitem" data-row-id="${escapeHtml(entry.id)}" data-row-index="${rowIndex}" tabindex="0">
      <div class="row-meta">
        <span class="row-id">${escapeHtml(entry.id)}</span>
        <span class="row-page">${escapeHtml(entry.pageId)}</span>
        <span class="row-state ${entry.proofState}">${stateLabel(entry.proofState)}</span>
      </div>
      <div class="row-body">
        <div class="mini-matrix">${renderMatrixHtml(entry.cells, entry.id)}</div>
        <div class="row-text">
          <div class="source-text">${escapeHtml(entry.sourceText)}</div>
          <div class="braille-text" data-braille-font>${entry.braille}</div>
          <div class="annotation-ref">${entry.annotationId ? `注音 ${escapeHtml(entry.annotationId)}` : "无独立注音"} · ${escapeHtml(entry.title)}</div>
        </div>
      </div>
    </article>
  `;
}

function appendEntries(entries: readonly BrailleEntry[], startIndex: number): void {
  const list = document.querySelector<HTMLElement>("#entry-list");
  if (!list || !batch) return;
  const activeId = readyState.activeRowId ?? batch.initialEntries[0]?.id ?? "";
  const html = entries
    .map((entry, offset) => renderEntryRowHtml(entry, startIndex + offset, activeId))
    .join("");
  list.insertAdjacentHTML("beforeend", html);
  for (const entry of entries) entryById.set(entry.id, entry);
  readyState.renderedEntries += entries.length;
  updateProgress();
}

function updateProgress(): void {
  const count = document.querySelector<HTMLElement>("#row-count");
  const progress = document.querySelector<HTMLElement>("#list-progress");
  const chunkStatus = document.querySelector<HTMLElement>("#chunk-status");
  if (count && batch) count.textContent = `${readyState.renderedEntries} / ${batch.entryCount}`;
  if (progress) {
    progress.textContent = readyState.ready
      ? `全部 ${batch?.entryCount ?? readyState.totalEntries} 行已渲染，当前行保持固定`
      : `已渲染 ${readyState.renderedEntries} 行；分片 ${readyState.chunksLoaded}/${readyState.chunksTotal}`;
  }
  if (chunkStatus) {
    chunkStatus.textContent = readyState.ready
      ? `数据分片 ${readyState.chunksTotal}/${readyState.chunksTotal} 完成 · IME 与 CLS 记录写入本机 artifacts`
      : "首块先呈现；其余分片按固定格位追加，不重置当前行";
  }
}

function snapshotGeometry(): GeometrySnapshot {
  const rectOf = (selector: string): DOMRect | null => document.querySelector(selector)?.getBoundingClientRect() ?? null;
  const activeRow = document.querySelector<HTMLElement>(".entry-row.is-active");
  const list = document.querySelector<HTMLElement>("#entry-list");
  return {
    at: Number(performance.now().toFixed(3)),
    activeRowTop: Number((activeRow?.getBoundingClientRect().top ?? 0).toFixed(3)),
    activeRowBottom: Number((activeRow?.getBoundingClientRect().bottom ?? 0).toFixed(3)),
    listScrollTop: Number((list?.scrollTop ?? 0).toFixed(3)),
    previewTop: Number((rectOf("#preview-card")?.top ?? 0).toFixed(3)),
    legendTop: Number((rectOf("#legend-card")?.top ?? 0).toFixed(3)),
    hintTop: Number((rectOf("#pager-card")?.top ?? 0).toFixed(3)),
  };
}

function showEntry(entry: BrailleEntry): void {
  readyState.activeRowId = entry.id;
  document.querySelectorAll<HTMLElement>(".entry-row.is-active").forEach((row) => row.classList.remove("is-active"));
  document.querySelector<HTMLElement>(`.entry-row[data-row-id="${CSS.escape(entry.id)}"]`)?.classList.add("is-active");

  const badge = document.querySelector<HTMLElement>("#active-row-badge");
  if (badge) badge.textContent = `${entry.id} · ${entry.pageId}`;

  const activeContent = document.querySelector<HTMLElement>("#active-row-content");
  if (activeContent) {
    activeContent.innerHTML = `
      <div class="active-meta">
        <span><strong>${escapeHtml(entry.id)}</strong></span>
        <span>${escapeHtml(entry.pageId)} 第 ${entry.rowInPage} 格</span>
        <span>修订 ${escapeHtml(entry.revisionCode)}</span>
        <span>掩码 ${entry.cells.join("·")}</span>
      </div>
      <p class="active-source">${escapeHtml(entry.sourceText)}</p>
    `;
  }

  if (previewView) {
    previewView.setMasks(entry.cells);
    const readout = document.querySelector<HTMLElement>("#braille-readout");
    if (readout) readout.textContent = masksToBraille(entry.cells);
    const signature = document.querySelector<HTMLElement>("#preview-signature");
    if (signature) signature.textContent = previewView.getSignature();
  }

  const annotation = batch?.annotations.find((item) => item.rowId === entry.id);
  const input = document.querySelector<HTMLInputElement>("#annotation-input");
  if (input) input.value = annotation?.hanzi ?? "";

  const page = batch?.pages.find((item) => item.pageNumber === entry.pageNumber);
  const hint = document.querySelector<HTMLElement>("#pagination-hint");
  const pageBadge = document.querySelector<HTMLElement>("#page-badge");
  if (hint) hint.textContent = `${page?.hint ?? entry.pageId}；当前点校行 ${entry.id}，输入更新只刷新右侧固定格位预览。`;
  if (pageBadge) pageBadge.textContent = page ? `${page.pageNumber}/${page.totalPages}` : entry.pageId;
}

async function loadPaginationLegend(): Promise<{ requestedAt: number; complete: boolean; naturalWidth: number }> {
  const button = document.querySelector<HTMLButtonElement>("#btn-pagination-legend");
  const slot = document.querySelector<HTMLElement>("#pagination-legend-slot");
  if (!button || !slot) return { requestedAt: 0, complete: false, naturalWidth: 0 };
  const existing = slot.querySelector<HTMLImageElement>("img");
  if (paginationLoaded && existing) {
    return { requestedAt: 0, complete: existing.complete, naturalWidth: existing.naturalWidth };
  }
  const requestedAt = performance.now();
  button.disabled = true;
  button.textContent = "分页图例加载中…";
  slot.hidden = false;
  const image = document.createElement("img");
  image.src = "/resources/legend/pagination-legend.svg";
  image.alt = "分页与校次图例：当前校次、普通条目、分页边界和修订标记";
  image.width = 560;
  image.height = 150;
  slot.appendChild(image);
  await image.decode().catch(() => new Promise<void>((resolve) => {
    image.addEventListener("load", () => resolve(), { once: true });
    image.addEventListener("error", () => resolve(), { once: true });
  }));
  paginationLoaded = true;
  button.setAttribute("aria-expanded", "true");
  button.textContent = "分页图例已展开（懒加载资源已发起）";
  return { requestedAt: Number(requestedAt.toFixed(3)), complete: image.complete, naturalWidth: image.naturalWidth };
}

function paintFontStatus(fontEffectiveAt: number | null, fontLoadCalledAt: number): void {
  const pill = document.querySelector<HTMLElement>("#font-status");
  if (!pill) return;
  if (fontEffectiveAt !== null) {
    pill.classList.add("is-good");
    pill.dataset.state = "effective";
    pill.textContent = `盲文字体生效 ${Math.round(fontEffectiveAt - fontLoadCalledAt)}ms 内`;
  } else if (document.fonts?.check("20px \"BrailleProof\"", "⠿")) {
    pill.classList.add("is-good");
    pill.dataset.state = "check-true";
    pill.textContent = "盲文字体检查通过";
  } else {
    pill.dataset.state = "loading";
    pill.textContent = "盲文字体加载中（点阵不依赖）";
  }
}

async function bootstrap(): Promise<void> {
  const fontLoadCalledAt = performance.now();
  let fontEffectiveAt: number | null = null;
  const fontReady = typeof document.fonts !== "undefined"
    ? document.fonts.load('20px "BrailleProof"', "⠿").then(() => {
        const effectiveAt = performance.now();
        fontEffectiveAt = effectiveAt;
        paintFontStatus(effectiveAt, fontLoadCalledAt);
        if (firstMarker) {
          firstMarker.fontEffectiveAt = Number(effectiveAt.toFixed(3));
          const fcp = firstMarker.firstContentfulPaintMs;
          firstMarker.unstyledWindowMs = fcp === null ? null : Number(Math.max(0, effectiveAt - fcp).toFixed(3));
          window.__BRAILLE_FIRST__ = { ...firstMarker };
        }
        return effectiveAt;
      }).catch(() => null)
    : Promise.resolve(null);

  const params = new URLSearchParams(location.search);
  const batchPath = params.get("batch") ?? "/data/batch-240/index.json";
  const batchUrl = new URL(batchPath, location.origin);
  const response = await fetch(batchUrl, { cache: "no-store" });
  if (!response.ok) throw new Error(`batch fetch failed: ${response.status} ${batchUrl.pathname}`);
  batch = (await response.json()) as BatchIndex;
  readyState.totalEntries = batch.entryCount;
  readyState.chunksTotal = batch.chunkFiles.length;

  renderShell(batch);
  paintFontStatus(fontEffectiveAt, fontLoadCalledAt);

  const initialActive = batch.initialEntries[0];
  if (!initialActive) throw new Error("batch has no initial entries");
  readyState.activeRowId = initialActive.id;
  for (const entry of batch.initialEntries) entryById.set(entry.id, entry);
  readyState.renderedEntries = batch.initialEntries.length;

  const list = document.querySelector<HTMLElement>("#entry-list");
  if (!list) throw new Error("missing entry list");
  list.insertAdjacentHTML(
    "beforeend",
    batch.initialEntries
      .map((entry, index) => renderEntryRowHtml(entry, index, initialActive.id))
      .join(""),
  );
  updateProgress();

  const previewHost = document.querySelector<HTMLElement>("#live-dot-preview");
  const readout = document.querySelector<HTMLElement>("#braille-readout");
  const candidateStrip = document.querySelector<HTMLElement>("#candidate-strip");
  const imeStatus = document.querySelector<HTMLElement>("#ime-status");
  const input = document.querySelector<HTMLInputElement>("#annotation-input");
  if (!previewHost || !readout || !candidateStrip || !imeStatus || !input) {
    throw new Error("missing IME or preview elements");
  }
  previewView = mountDotMatrix(previewHost, PREVIEW_CELL_COUNT, initialActive.id);
  previewView.setMasks(initialActive.cells);
  readout.textContent = masksToBraille(initialActive.cells);
  const signature = document.querySelector<HTMLElement>("#preview-signature");
  if (signature) signature.textContent = previewView.getSignature();
  showEntry(initialActive);

  imeController = new ImeController(
    input,
    previewView,
    readout,
    candidateStrip,
    imeStatus,
    initialActive.cells,
    input.value,
  );

  const api: BrailleAppApi = {
    getFirstMarker: () => window.__BRAILLE_FIRST__ ?? null,
    getReady: () => ({ ...readyState }),
    getClsSince: (startTime) => observation.getClsSince(startTime),
    getCls: () => observation.getCls(),
    snapshotGeometry,
    runImeSequence: (sequence) => {
      if (!imeController) return Promise.reject(new Error("IME controller is not ready"));
      return runImeSequence(imeController, observation, snapshotGeometry, sequence);
    },
    loadPaginationLegend,
    selectRow: (rowId) => {
      const entry = entryById.get(rowId);
      if (entry) showEntry(entry);
    },
    getBuildInfo: () => BUILD_INFO,
  };
  window.__BRAILLE_APP__ = api;

  list.addEventListener("click", (event) => {
    const row = (event.target as HTMLElement).closest<HTMLElement>(".entry-row");
    if (row?.dataset.rowId) api.selectRow(row.dataset.rowId);
  });
  list.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const row = (event.target as HTMLElement).closest<HTMLElement>(".entry-row");
    if (row?.dataset.rowId) {
      event.preventDefault();
      api.selectRow(row.dataset.rowId);
    }
  });
  document.querySelector<HTMLButtonElement>("#btn-pagination-legend")?.addEventListener("click", () => {
    void loadPaginationLegend();
  });

  await waitForNextFrames(2);
  const firstRow = document.querySelector<HTMLElement>(`.entry-row[data-row-index="0"]`);
  const verification = firstRow ? verifyMatrix(firstRow, initialActive.cells) : {
    ok: false,
    verifiedDots: 0,
    totalDots: initialActive.cells.length * 6,
    mismatches: ["missing-first-row"],
  };
  await waitForNextFrames(1);
  if (firstContentfulPaintMs === null) {
    const paintEntries = performance.getEntriesByType("paint") as PerformanceEntry[];
    const fcp = paintEntries.find((entry) => entry.name === "first-contentful-paint") as
      | (PerformanceEntry & { startTime: number })
      | undefined;
    if (fcp) firstContentfulPaintMs = Number(fcp.startTime.toFixed(3));
  }
  const fcp = firstContentfulPaintMs;
  firstMarker = {
    navigationStartMs: 0,
    firstContentfulPaintMs: fcp === null ? null : Number(fcp.toFixed(3)),
    firstVisibleFrameMs: Number(performance.now().toFixed(3)),
    firstCorrectDotMs: Number(performance.now().toFixed(3)),
    fontLoadCalledAt: Number(fontLoadCalledAt.toFixed(3)),
    fontEffectiveAt,
    fontCheckAtFirstCorrect: document.fonts?.check('20px "BrailleProof"', "⠿") ?? false,
    unstyledWindowMs: fontEffectiveAt !== null && fcp !== null
      ? Number(Math.max(0, fontEffectiveAt - fcp).toFixed(3))
      : null,
    verifiedDots: verification.verifiedDots,
    verificationOk: verification.ok,
    mismatches: verification.mismatches,
  };
  window.__BRAILLE_FIRST__ = { ...firstMarker };
  if (!verification.ok) console.error("[braille] first entry matrix verification failed", verification.mismatches);
  void firstContentfulPaintReady.then((fcp) => {
    if (!firstMarker) return;
    firstMarker.firstContentfulPaintMs = Number(fcp.toFixed(3));
    if (firstMarker.fontEffectiveAt !== null) {
      firstMarker.unstyledWindowMs = Number(Math.max(0, firstMarker.fontEffectiveAt - fcp).toFixed(3));
    }
    window.__BRAILLE_FIRST__ = { ...firstMarker };
  });

  for (let chunkIndex = 0; chunkIndex < batch.chunkFiles.length; chunkIndex += 1) {
    const chunkFile = batch.chunkFiles[chunkIndex];
    const chunkUrl = new URL(chunkFile, batchUrl).toString();
    const chunkResponse = await fetch(chunkUrl, { cache: "no-store" });
    if (!chunkResponse.ok) throw new Error(`chunk fetch failed: ${chunkResponse.status} ${chunkFile}`);
    const chunk = (await chunkResponse.json()) as { entries: BrailleEntry[] };
    appendEntries(chunk.entries, readyState.renderedEntries);
    readyState.chunksLoaded = chunkIndex + 1;
    updateProgress();
    await waitForNextFrames(1);
  }

  readyState.ready = true;
  const readyBadge = document.querySelector<HTMLElement>("#ready-badge");
  if (readyBadge) {
    readyBadge.classList.add("is-good");
    readyBadge.textContent = `${batch.entryCount} 行全部就绪`;
  }
  if (list) list.setAttribute("aria-busy", "false");
  updateProgress();
  const footer = document.querySelector<HTMLElement>("#footer-metrics");
  if (footer) footer.textContent = `已渲染 ${document.querySelectorAll(".entry-row").length} 行；CLS 缓冲 ${observation.getCls().length} 条；当前行位置保持稳定`;
  await fontReady;
}

bootstrap().catch((error: unknown) => {
  readyState.error = error instanceof Error ? error.message : String(error);
  const badge = document.getElementById("ready-badge");
  if (badge) {
    badge.textContent = "样例加载失败";
    badge.style.color = "#991b1b";
  }
  const status = document.getElementById("ime-status");
  if (status) status.textContent = `加载错误：${readyState.error}`;
  console.error("[braille] bootstrap failed", error);
});
