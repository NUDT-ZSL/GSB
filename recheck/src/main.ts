declare const __PROFILE__: string | undefined;

import "./styles.css";

const PROFILE = typeof __PROFILE__ !== "undefined" ? __PROFILE__ : "current";

type ScaleKey = "empty" | "single" | "p600" | "scale3";
type GroupKey = "page-switch" | "line-spacing" | "indent" | "control";

interface PageMeta {
  pageId: string;
  pageNo: number;
  revision: string;
  rowCount: number;
}

interface DataIndex {
  revision: string;
  scale: ScaleKey;
  label: string;
  pageCount: number;
  totalRows: number;
  pages: PageMeta[];
}

interface BrailleRow {
  id: string;
  rowIndex: number;
  cellCount: number;
  cells: number[];
  braille: string;
  brailleResourceId: string;
  text: string;
  signature: string;
}

interface PageData {
  schema: string;
  scale: ScaleKey;
  pageId: string;
  pageNo: number;
  revision: string;
  rowCount: number;
  rows: BrailleRow[];
}

interface Descriptor {
  controlId: string;
  tag: string;
  role: string | null;
  name: string;
  value: string | null;
  valueText: string | null;
  checked: boolean | null;
  pressed: boolean | null;
  selected: boolean | null;
  focused: boolean;
  disabled: boolean;
  visible: boolean;
}

interface OpRecord {
  stepId: string;
  group: GroupKey | string;
  phaseLabel: string;
  note: string;
  profile: string;
  inputAt: number;
  costSplitMs: {
    load: number;
    layout: number;
    axApp: number;
    axDefer: number;
  };
}

const GROUP_LABEL: Record<string, string> = {
  "page-switch": "切换版面页",
  "line-spacing": "修改行距",
  indent: "修改缩进",
  control: "控件聚焦与状态切换",
};

const params = new URLSearchParams(window.location.search);
const scale = (params.get("scale") || "p600") as ScaleKey;
const initialPage = Number(params.get("page") || "1");
const state = {
  scale,
  pageNo: initialPage > 0 ? initialPage : 1,
  spacing: clampNumber(Number(params.get("spacing") || "125"), 100, 200),
  indent: clampNumber(Number(params.get("indent") || "0"), 0, 8),
  texture: params.get("texture") !== "0",
  contrast: params.get("contrast") === "1",
  braille: params.get("braille") !== "0",
  readingIndex: Math.max(0, Number(params.get("row") || "0")),
  index: null as DataIndex | null,
  page: null as PageData | null,
  full: null as { pages: PageData[] } | null,
};

const metrics = {
  ready: null as null | {
    ready: true;
    atMs: number;
    profile: string;
    scale: ScaleKey;
    pageId: string;
    revision: string;
    totalRows: number;
    visibleRows: number;
    requiredRows: number;
  },
  cls: [] as Array<{ startTime: number; value: number; hadRecentInput: boolean; sources: string[] }>,
  ops: [] as OpRecord[],
  lastOp: null as OpRecord | null,
};

(window as unknown as { __GSB_METRICS__: typeof metrics }).__GSB_METRICS__ = metrics;
(window as unknown as { __GSB_READY__: unknown }).__GSB_READY__ = { ready: false };
(window as unknown as { __GSB_INDEX_READY__: boolean }).__GSB_INDEX_READY__ = false;

function clampNumber(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, value));
}

function pad4(value: number): string {
  return String(value).padStart(4, "0");
}

function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function $(id: string): HTMLElement {
  const element = document.getElementById(id);
  if (!element) throw new Error(`missing element #${id}`);
  return element;
}

const app = $("app");
app.innerHTML = `
  <header class="app-header">
    <div>
      <h1>盲文版面预览</h1>
      <p class="build-line" id="build-line">正在加载构建信息…</p>
    </div>
    <div class="env-badge" id="env-badge">Chromium 实测档位</div>
  </header>

  <section class="control-panel" aria-label="版面与排版控制">
    <fieldset class="control-group">
      <legend>版面页切换</legend>
      <div class="control-row">
        <button type="button" id="page-first" data-control-id="page-first">首页</button>
        <button type="button" id="page-prev" data-control-id="page-prev">← 上一页</button>
        <label class="field">
          <span>版面页</span>
          <select id="page-select" data-control-id="page-select" aria-label="版面页选择"></select>
        </label>
        <button type="button" id="page-next" data-control-id="page-next">下一页 →</button>
        <button type="button" id="page-last" data-control-id="page-last">末页</button>
      </div>
      <div class="control-row">
        <label class="field">
          <span>跳转页码</span>
          <input id="page-jump" data-control-id="page-jump" type="number" min="1" max="600" step="1" value="1" aria-label="跳转到指定版面页页码" />
        </label>
        <button type="button" id="page-jump-go" data-control-id="page-jump-go">跳转</button>
      </div>
    </fieldset>

    <fieldset class="control-group">
      <legend>行距与缩进调整</legend>
      <label class="slider-field">
        <span>行距</span>
        <input id="spacing" data-control-id="spacing" type="range" min="100" max="200" step="1" value="125" aria-label="行距" aria-valuetext="1.25 倍" />
        <output id="spacing-output">1.25×</output>
      </label>
      <div class="preset-row">
        <button type="button" id="spacing-compact" data-control-id="spacing-compact" aria-pressed="false">紧凑</button>
        <button type="button" id="spacing-standard" data-control-id="spacing-standard" aria-pressed="true">标准</button>
        <button type="button" id="spacing-loose" data-control-id="spacing-loose" aria-pressed="false">宽松</button>
      </div>
      <label class="slider-field" style="margin-top:10px">
        <span>首行缩进</span>
        <input id="indent" data-control-id="indent" type="range" min="0" max="8" step="1" value="0" aria-label="首行缩进" aria-valuetext="0 字符" />
        <output id="indent-output">0 字符</output>
      </label>
      <div class="control-row" style="margin-top:8px">
        <button type="button" id="indent-dec" data-control-id="indent-dec" aria-label="减少缩进">−</button>
        <button type="button" id="indent-inc" data-control-id="indent-inc" aria-label="增加缩进">＋</button>
      </div>
    </fieldset>

    <fieldset class="control-group">
      <legend>显示选项</legend>
      <div class="control-row" style="flex-direction:column;align-items:stretch;gap:8px">
        <button type="button" class="switch" id="toggle-texture" data-control-id="toggle-texture" role="switch" aria-checked="true">
          <span class="switch-track" aria-hidden="true"><span class="switch-thumb"></span></span>
          <span class="switch-text">点阵贴图</span>
        </button>
        <button type="button" class="switch" id="toggle-contrast" data-control-id="toggle-contrast" role="switch" aria-checked="false">
          <span class="switch-track" aria-hidden="true"><span class="switch-thumb"></span></span>
          <span class="switch-text">高对比点阵</span>
        </button>
        <button type="button" class="switch" id="toggle-braille" data-control-id="toggle-braille" role="switch" aria-checked="true">
          <span class="switch-track" aria-hidden="true"><span class="switch-thumb"></span></span>
          <span class="switch-text">盲文文字资源</span>
        </button>
      </div>
      <div class="reading-row" style="margin-top:10px">
        <button type="button" id="row-prev" data-control-id="row-prev">上一阅读行</button>
        <button type="button" id="row-next" data-control-id="row-next">下一阅读行</button>
      </div>
    </fieldset>
  </section>

  <main class="workspace">
    <section id="preview-region" data-control-id="preview-region" class="preview-region" role="region" aria-label="盲文版面预览">
      <div id="preview-scroll" class="preview-scroll">
        <div id="rows-container" class="rows"></div>
        <div id="empty-state" class="empty-state" hidden>
          <div>
            <strong>空版面</strong>
            当前版面页没有点阵行；这是有效空态，不是空白加载失败。
          </div>
        </div>
      </div>
      <div class="preview-hud">
        <span id="preview-status">等待版面数据</span>
        <span id="visible-count">可见行 0/0</span>
        <span id="cls-count">CLS 0</span>
        <span id="build-id-hud">${PROFILE}</span>
      </div>
    </section>

    <aside class="resource-panel" aria-label="盲文文字资源详情">
      <h2>当前阅读行资源</h2>
      <div id="resource-detail"></div>
      <details>
        <summary>本页盲文文字资源清单</summary>
        <div id="resource-list" class="resource-list" style="margin-top:8px"></div>
      </details>
    </aside>
  </main>

  <div id="live-status" class="sr-only" role="status" aria-live="polite" aria-atomic="true"></div>
`;

const buildLine = $("build-line");
const envBadge = $("env-badge");
const pageSelect = $("page-select") as HTMLSelectElement;
const pageJump = $("page-jump") as HTMLInputElement;
const spacing = $("spacing") as HTMLInputElement;
const indent = $("indent") as HTMLInputElement;
const spacingOutput = $("spacing-output");
const indentOutput = $("indent-output");
const spacingCompact = $("spacing-compact") as HTMLButtonElement;
const spacingStandard = $("spacing-standard") as HTMLButtonElement;
const spacingLoose = $("spacing-loose") as HTMLButtonElement;
const indentDec = $("indent-dec") as HTMLButtonElement;
const indentInc = $("indent-inc") as HTMLButtonElement;
const toggleTexture = $("toggle-texture") as HTMLButtonElement;
const toggleContrast = $("toggle-contrast") as HTMLButtonElement;
const toggleBraille = $("toggle-braille") as HTMLButtonElement;
const rowsContainer = $("rows-container");
const emptyState = $("empty-state");
const previewScroll = $("preview-scroll");
const previewRegion = $("preview-region");
const previewStatus = $("preview-status");
const visibleCount = $("visible-count");
const clsCount = $("cls-count");
const resourceDetail = $("resource-detail");
const resourceList = $("resource-list");
const liveStatus = $("live-status");

const pageCache = new Map<number, PageData>();

function setLive(message: string): void {
  liveStatus.textContent = message;
}

function describeControl(element: Element): Descriptor {
  const htmlElement = element as HTMLElement;
  let name = element.getAttribute("aria-label") || "";
  if (!name) {
    const labelledBy = element.getAttribute("aria-labelledby");
    if (labelledBy) {
      name = labelledBy
        .split(/\s+/)
        .map((id) => document.getElementById(id)?.textContent?.trim() || "")
        .filter(Boolean)
        .join(" ");
    }
  }
  if (!name) name = (element.textContent || "").replace(/\s+/g, " ").trim();
  const input = element as HTMLInputElement | HTMLSelectElement;
  return {
    controlId: element.getAttribute("data-control-id") || element.id || "unknown",
    tag: element.tagName.toLowerCase(),
    role: element.getAttribute("role"),
    name,
    value: "value" in input ? String(input.value ?? "") : null,
    valueText: element.getAttribute("aria-valuetext"),
    checked: element.getAttribute("aria-checked") !== null
      ? element.getAttribute("aria-checked") === "true"
      : "checked" in input
        ? Boolean((input as HTMLInputElement).checked)
        : null,
    pressed: element.getAttribute("aria-pressed") !== null
      ? element.getAttribute("aria-pressed") === "true"
      : null,
    selected: element.getAttribute("aria-selected") === "true" || (element as HTMLOptionElement).selected === true,
    focused: document.activeElement === htmlElement,
    disabled: Boolean((element as HTMLButtonElement).disabled) || element.getAttribute("aria-disabled") === "true",
    visible: Boolean(htmlElement.offsetWidth || htmlElement.offsetHeight || htmlElement.getClientRects().length),
  };
}

function allDescriptors(): Descriptor[] {
  return Array.from(document.querySelectorAll<HTMLElement>("[data-control-id]")).map(describeControl);
}

function visibleRowSignatures(): Array<{ id: string; signature: string; visible: boolean }> {
  const view = previewScroll.getBoundingClientRect();
  const clipTop = Math.max(view.top, 0);
  const clipBottom = Math.min(view.bottom, window.innerHeight);
  return Array.from(rowsContainer.querySelectorAll<HTMLElement>(".braille-row")).map((row) => {
    const rect = row.getBoundingClientRect();
    const visible = rect.width > 0 && rect.height > 0 && rect.bottom > clipTop + 1 && rect.top < clipBottom - 1;
    return { id: row.dataset.rowId || "", signature: row.dataset.signature || "", visible };
  }).filter((row) => row.visible);
}

function captureVisibleSignatures(): string[] {
  return visibleRowSignatures().map((row) => row.signature);
}

function cellHtml(mask: number): string {
  const visualBitOrder = [0, 3, 1, 4, 2, 5];
  const dots = visualBitOrder
    .map((bit) => `<span class="dot ${mask & (1 << bit) ? "is-on" : ""}"></span>`)
    .join("");
  return `<span class="cell" aria-hidden="true">${dots}</span>`;
}

function renderPageRows(page: PageData): void {
  rowsContainer.innerHTML = page.rows
    .map(
      (row) => `
      <article class="braille-row" data-row-id="${escapeHtml(row.id)}" data-signature="${escapeHtml(row.signature)}" data-region="braille-row">
        <div class="row-meta">
          <span class="row-id">${escapeHtml(row.id)}</span>
          <span class="row-braille-text" aria-hidden="true">${escapeHtml(row.braille)}</span>
        </div>
        <div class="cells" data-region="dot-cells">${row.cells.map(cellHtml).join("")}</div>
        <span class="row-accessible-text">盲文点阵行 ${escapeHtml(row.id)}，盲文文字资源 ${escapeHtml(row.brailleResourceId)}：${escapeHtml(row.text)}</span>
        <span class="row-resource sr-only">${escapeHtml(row.brailleResourceId)} · ${escapeHtml(row.text)}</span>
      </article>`,
    )
    .join("");
  emptyState.hidden = page.rowCount > 0;
  rowsContainer.hidden = page.rowCount === 0;
}

function renderResourceDetail(row: BrailleRow | null): void {
  if (!row) {
    resourceDetail.innerHTML = `<div class="resource-card"><strong>空版面</strong><p>当前页没有盲文文字资源条目。</p></div>`;
    resourceList.innerHTML = "";
    return;
  }
  resourceDetail.innerHTML = `
    <div class="resource-card">
      <strong>${escapeHtml(row.brailleResourceId)}</strong>
      <code>${escapeHtml(row.id)}</code>
      <div class="braille-large" aria-hidden="true">${escapeHtml(row.braille)}</div>
      <div>${escapeHtml(row.text)}</div>
    </div>`;
  resourceList.innerHTML = pageCache
    .get(state.pageNo)
    ?.rows.map(
      (item, index) =>
        `<button type="button" data-row-index="${index}"><span>${escapeHtml(item.id)}</span><span>${escapeHtml(item.braille)}</span></button>`,
    )
    .join("") || "";
  resourceList.querySelectorAll<HTMLButtonElement>("button[data-row-index]").forEach((button) => {
    button.addEventListener("click", () => selectReading(Number(button.dataset.rowIndex)));
  });
}

function selectReading(index: number, options: { scroll?: boolean; announce?: boolean } = {}): void {
  const page = state.page;
  if (!page || page.rowCount === 0) {
    state.readingIndex = 0;
    renderResourceDetail(null);
    return;
  }
  state.readingIndex = clampNumber(index, 0, page.rowCount - 1);
  const rows = Array.from(rowsContainer.querySelectorAll<HTMLElement>(".braille-row"));
  rows.forEach((row, index) => row.classList.toggle("is-reading", index === state.readingIndex));
  const active = rows[state.readingIndex];
  if (options.scroll !== false && active) active.scrollIntoView({ block: "nearest", inline: "nearest" });
  renderResourceDetail(page.rows[state.readingIndex]);
  if (options.announce !== false) setLive(`当前阅读第 ${state.pageNo} 页第 ${state.readingIndex + 1}/${page.rowCount} 行`);
  syncAccessibility();
}

function applyAppearance(): void {
  document.documentElement.style.setProperty("--spacing-value", String(state.spacing));
  rowsContainer.style.setProperty("--row-gap", `${2 + (state.spacing - 100) * 0.12}px`);
  document.body.classList.toggle("texture-on", state.texture);
  document.body.classList.toggle("high-contrast", state.contrast);
  document.body.classList.toggle("braille-off", !state.braille);
}

function syncAccessibility(): void {
  const index = state.index;
  const page = state.page;
  if (!index || !page) return;
  const visible = visibleRowSignatures().length;
  pageSelect.value = String(state.pageNo);
  pageSelect.setAttribute(
    "aria-label",
    `版面页选择，当前第 ${state.pageNo} 页，共 ${index.pageCount} 页，${page.pageId}，修订标记 ${page.revision}`,
  );
  pageJump.value = String(state.pageNo);
  pageJump.max = String(index.pageCount);
  pageJump.setAttribute("aria-label", `跳转到指定版面页页码，当前第 ${state.pageNo} 页，共 ${index.pageCount} 页`);
  spacing.value = String(state.spacing);
  spacing.setAttribute("aria-valuetext", `${(state.spacing / 100).toFixed(2)} 倍`);
  spacingOutput.textContent = `${(state.spacing / 100).toFixed(2)}×`;
  spacingCompact.setAttribute("aria-pressed", String(state.spacing === 100));
  spacingStandard.setAttribute("aria-pressed", String(state.spacing === 125));
  spacingLoose.setAttribute("aria-pressed", String(state.spacing === 150));
  indent.value = String(state.indent);
  indent.setAttribute("aria-valuetext", `${state.indent} 字符`);
  indentOutput.textContent = `${state.indent} 字符`;
  indentDec.disabled = state.indent <= 0;
  indentInc.disabled = state.indent >= 8;
  toggleTexture.setAttribute("aria-checked", String(state.texture));
  toggleContrast.setAttribute("aria-checked", String(state.contrast));
  toggleBraille.setAttribute("aria-checked", String(state.braille));
  previewRegion.setAttribute(
    "aria-label",
    `盲文版面预览：第 ${state.pageNo}/${index.pageCount} 页，版面 ${page.pageId}，修订标记 ${page.revision}，本页 ${page.rowCount} 个点阵行、每行 24 个单元，当前阅读第 ${Math.min(state.readingIndex + 1, Math.max(page.rowCount, 1))}/${Math.max(page.rowCount, 1)} 行`,
  );
  previewStatus.textContent = `${page.pageId} · ${page.revision} · 可见 ${visible}/${page.rowCount} 行`;
  visibleCount.textContent = `可见点阵行 ${visible}/${page.rowCount}（阈值 ${Math.ceil(page.rowCount / 2)}）`;
  clsCount.textContent = `CLS ${metrics.cls.reduce((sum, item) => sum + item.value, 0).toFixed(4)}`;
}

async function loadPage(pageNo: number): Promise<PageData> {
  const cached = pageCache.get(pageNo);
  if (cached) return cached;
  const response = await fetch(`/data/${state.scale}/pages/P-${pad4(pageNo)}.json`, { cache: "no-store" });
  if (!response.ok) throw new Error(`page request failed ${response.status}`);
  const page = (await response.json()) as PageData;
  pageCache.set(pageNo, page);
  return page;
}

async function loadLegacyBootstrap(): Promise<void> {
  const tasks: Promise<unknown>[] = [];
  tasks.push(
    fetch(`/data/${state.scale}/full.json`, { cache: "no-store" })
      .then((response) => response.json() as Promise<{ pages: PageData[] }>)
      .then((full) => {
        state.full = full;
      }),
  );
  try {
    const font = new FontFace("BrailleFull", "url(/resources/fonts/braille-full.ttf)", { display: "swap" });
    tasks.push(font.load().then((loaded) => document.fonts.add(loaded)));
  } catch {
    // The network request is still emitted by the preload/resource fallback in legacy probes.
  }
  for (let index = 0; index < 12; index += 1) {
    const src = `/resources/textures/legacy/tex-${String(index).padStart(2, "0")}.png`;
    tasks.push(
      new Promise((resolve, reject) => {
        const image = new Image();
        image.onload = () => resolve(true);
        image.onerror = reject;
        image.src = src;
      }),
    );
  }
  tasks.push(
    new Promise((resolve, reject) => {
      const image = new Image();
      image.onload = () => resolve(true);
      image.onerror = reject;
      image.src = "/resources/textures/dot-on@2x.png";
    }),
    new Promise((resolve, reject) => {
      const image = new Image();
      image.onload = () => resolve(true);
      image.onerror = reject;
      image.src = "/resources/textures/dot-off@2x.png";
    }),
  );
  await Promise.allSettled(tasks);
}

async function runMeasuredOp(
  group: GroupKey,
  note: string,
  action: (op: OpRecord) => Promise<void> | void,
  options: { deferAxMs?: number } = {},
): Promise<OpRecord> {
  const hint = (window as unknown as { __GSB_CURRENT_STEP__?: Partial<OpRecord> & { stepId?: string } })
    .__GSB_CURRENT_STEP__;
  const op: OpRecord = {
    stepId: hint?.stepId || `AUTO-${metrics.ops.length + 1}`,
    group: hint?.group || group,
    phaseLabel: GROUP_LABEL[hint?.group || group] || group,
    note: hint?.note || note,
    profile: PROFILE,
    inputAt: performance.now(),
    costSplitMs: { load: 0, layout: 0, axApp: 0, axDefer: options.deferAxMs || 0 },
  };
  const layoutStart = performance.now();
  await action(op);
  op.costSplitMs.layout = performance.now() - layoutStart;
  if (options.deferAxMs && options.deferAxMs > 0) {
    await new Promise((resolve) => setTimeout(resolve, options.deferAxMs));
  }
  const axStart = performance.now();
  syncAccessibility();
  op.costSplitMs.axApp = performance.now() - axStart;
  metrics.ops.push(op);
  metrics.lastOp = op;
  return op;
}

async function switchPage(targetNo: number, note: string): Promise<OpRecord> {
  return runMeasuredOp(
    "page-switch",
    note,
    async (op) => {
      const target = clampNumber(targetNo, 1, state.index?.pageCount || 600);
      state.pageNo = target;
      const loadStart = performance.now();
      if (PROFILE === "legacy" && state.full?.pages[target - 1]) {
        state.page = state.full.pages[target - 1];
      } else {
        state.page = await loadPage(target);
      }
      op.costSplitMs.load = performance.now() - loadStart;
      state.readingIndex = Math.min(state.readingIndex, Math.max(0, state.page.rowCount - 1));
      applyAppearance();
      renderPageRows(state.page);
      if (PROFILE === "legacy") {
        state.readingIndex = 0;
        previewScroll.scrollTop = 0;
      }
      selectReading(state.readingIndex, { scroll: false, announce: false });
      setLive(`已切换到第 ${target} 页 ${state.page.pageId}，修订标记 ${state.page.revision}`);
    },
    { deferAxMs: PROFILE === "legacy" ? 170 : 0 },
  );
}

function changeSpacing(value: number, note: string): Promise<OpRecord> {
  return runMeasuredOp("line-spacing", note, () => {
    state.spacing = clampNumber(Math.round(value), 100, 200);
    applyAppearance();
    if (PROFILE === "legacy" && state.page) {
      renderPageRows(state.page);
      selectReading(state.readingIndex, { scroll: false, announce: false });
    }
    void previewScroll.offsetHeight;
    setLive(`行距已调整为 ${(state.spacing / 100).toFixed(2)} 倍`);
  });
}

function changeIndent(value: number, note: string): Promise<OpRecord> {
  return runMeasuredOp("indent", note, () => {
    state.indent = clampNumber(Math.round(value), 0, 8);
    applyAppearance();
    if (PROFILE === "legacy" && state.page) {
      renderPageRows(state.page);
      selectReading(state.readingIndex, { scroll: false, announce: false });
    }
    void previewScroll.offsetHeight;
    setLive(`首行缩进已调整为 ${state.indent} 字符`);
  });
}

function toggleDisplay(key: "texture" | "contrast" | "braille", note: string): Promise<OpRecord> {
  return runMeasuredOp("control", note, () => {
    state[key] = !state[key];
    applyAppearance();
    if (key === "braille" && state.page) renderResourceDetail(state.page.rows[state.readingIndex] || null);
    setLive(`${note}：${state[key] ? "开启" : "关闭"}`);
  });
}

function moveReading(delta: number, note: string): Promise<OpRecord> {
  return runMeasuredOp("control", note, () => {
    selectReading(state.readingIndex + delta);
  });
}

pageSelect.addEventListener("change", () => void switchPage(Number(pageSelect.value), "下拉选择版面页"));
pageJump.addEventListener("keydown", (event) => {
  if (event.key === "Enter") void switchPage(Number(pageJump.value), "回车跳转版面页");
});
$("page-first").addEventListener("click", () => void switchPage(1, "点击首页"));
$("page-prev").addEventListener("click", () => void switchPage(state.pageNo - 1, "点击上一页"));
$("page-next").addEventListener("click", () => void switchPage(state.pageNo + 1, "点击下一页"));
$("page-last").addEventListener("click", () => void switchPage(state.index?.pageCount || 600, "点击末页"));
$("page-jump-go").addEventListener("click", () => void switchPage(Number(pageJump.value), "点击跳转"));
spacing.addEventListener("input", () => void changeSpacing(Number(spacing.value), "拖动或键盘调整行距"));
spacingCompact.addEventListener("click", () => void changeSpacing(100, "选择紧凑行距"));
spacingStandard.addEventListener("click", () => void changeSpacing(125, "选择标准行距"));
spacingLoose.addEventListener("click", () => void changeSpacing(150, "选择宽松行距"));
indent.addEventListener("input", () => void changeIndent(Number(indent.value), "拖动或键盘调整缩进"));
indentDec.addEventListener("click", () => void changeIndent(state.indent - 1, "减少缩进"));
indentInc.addEventListener("click", () => void changeIndent(state.indent + 1, "增加缩进"));
toggleTexture.addEventListener("click", () => void toggleDisplay("texture", "点阵贴图"));
toggleContrast.addEventListener("click", () => void toggleDisplay("contrast", "高对比点阵"));
toggleBraille.addEventListener("click", () => void toggleDisplay("braille", "盲文文字资源"));
$("row-prev").addEventListener("click", () => void moveReading(-1, "上一阅读行"));
$("row-next").addEventListener("click", () => void moveReading(1, "下一阅读行"));

try {
  const observer = new PerformanceObserver((list) => {
    for (const entry of list.getEntries()) {
      const shift = entry as PerformanceEntry & {
        value: number;
        hadRecentInput?: boolean;
        sources?: Array<{ node?: HTMLElement }>;
      };
      metrics.cls.push({
        startTime: entry.startTime,
        value: shift.value,
        hadRecentInput: Boolean(shift.hadRecentInput),
        sources: (shift.sources || []).map((source) => source.node?.dataset.region || source.node?.className || source.node?.nodeName || "unknown"),
      });
      clsCount.textContent = `CLS ${metrics.cls.reduce((sum, item) => sum + item.value, 0).toFixed(4)}`;
    }
  });
  observer.observe({ type: "layout-shift", buffered: true });
} catch {
  // LayoutShift is unavailable in older browsers; Playwright/Chromium 159 supports it.
}

(window as unknown as {
  __GSB_API__: {
    descriptor: (id: string) => Descriptor | null;
    allDescriptors: () => Descriptor[];
    visibleRowSignatures: () => string[];
    allRowSignatures: () => string[];
    prefetchPages: (numbers: number[]) => Promise<void>;
    setStep: (step: Partial<OpRecord>) => void;
    resetScroll: () => void;
  };
}).__GSB_API__ = {
  descriptor: (id) => {
    const element = document.querySelector<HTMLElement>(`[data-control-id="${id}"]`);
    return element ? describeControl(element) : null;
  },
  allDescriptors,
  visibleRowSignatures: captureVisibleSignatures,
  allRowSignatures: () => Array.from(rowsContainer.querySelectorAll<HTMLElement>(".braille-row")).map((row) => row.dataset.signature || ""),
  prefetchPages: async (numbers) => {
    for (const pageNo of numbers) await loadPage(pageNo);
  },
  setStep: (step) => {
    (window as unknown as { __GSB_CURRENT_STEP__?: Partial<OpRecord> }).__GSB_CURRENT_STEP__ = step;
  },
  resetScroll: () => {
    previewScroll.scrollTop = 0;
  },
};

async function boot(): Promise<void> {
  let buildInfo: { buildId?: string; profile?: string; dataRevision?: string } = {};
  try {
    const response = await fetch("/build-info.json", { cache: "no-store" });
    buildInfo = (await response.json()) as typeof buildInfo;
  } catch {
    buildInfo = { buildId: "build-info-missing", profile: PROFILE };
  }
  buildLine.textContent = `${buildInfo.buildId || "unknown-build"} · ${buildInfo.profile || PROFILE} · 数据 ${buildInfo.dataRevision || params.get("revision") || "local-batch"}`;
  envBadge.textContent = window.innerWidth < 700
    ? `窄屏辅助档 · ${window.innerWidth}px · DPR ${window.devicePixelRatio}`
    : `排版员桌面档 · ${window.innerWidth}px · DPR ${window.devicePixelRatio}`;

  const initialPage = await loadPage(state.pageNo);
  state.page = initialPage;
  state.pageNo = initialPage.pageNo;

  const populateIndex = (index: DataIndex): void => {
    state.index = index;
    pageSelect.innerHTML = index.pages
      .map((item) => `<option value="${item.pageNo}">第 ${item.pageNo} 页 · ${item.pageId} · ${item.revision}</option>`)
      .join("");
    (window as unknown as { __GSB_INDEX_READY__: boolean }).__GSB_INDEX_READY__ = true;
    syncAccessibility();
  };

  if (PROFILE === "legacy") {
    const index = await fetch(`/data/${state.scale}/index.json`, { cache: "no-store" }).then(
      (response) => response.json() as Promise<DataIndex>,
    );
    populateIndex(index);
    await loadLegacyBootstrap();
  } else {
    fetch(`/data/${state.scale}/index.json`, { cache: "no-store" })
      .then((response) => response.json() as Promise<DataIndex>)
      .then(populateIndex)
      .catch((error: unknown) => console.error("INDEX_LOAD_ERROR", error));
  }

  applyAppearance();
  renderPageRows(initialPage);
  selectReading(state.readingIndex, { scroll: false, announce: false });
  syncAccessibility();

  await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(null))));
  const visibleRows = visibleRowSignatures().length;
  metrics.ready = {
    ready: true,
    atMs: performance.now(),
    profile: PROFILE,
    scale: state.scale,
    pageId: initialPage.pageId,
    revision: initialPage.revision,
    totalRows: initialPage.rowCount,
    visibleRows,
    requiredRows: Math.ceil(initialPage.rowCount / 2),
  };
  (window as unknown as { __GSB_READY__: typeof metrics.ready }).__GSB_READY__ = metrics.ready;
  setLive(`盲文版面已可见：${initialPage.pageId}，${visibleRows}/${initialPage.rowCount} 行`);
}

void boot().catch((error: unknown) => {
  console.error("GSB_BOOT_ERROR", error);
  liveStatus.textContent = `版面加载失败：${error instanceof Error ? error.message : String(error)}`;
  (window as unknown as { __GSB_BOOT_ERROR__?: unknown }).__GSB_BOOT_ERROR__ = String(error);
});
