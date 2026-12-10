import "./styles.css";
import { buildDataset, filterBatches, parseSampleProfile } from "./core/samples.ts";
import {
  ALL_FILTER_VALUE,
  createDefaultFilters,
  REVIEW_STATUS_LABELS,
  REVIEW_STATUSES,
  SAMPLE_LABELS,
  type FilterState,
  type RoastBatch,
  type ReviewStatus,
  type SampleProfile,
} from "./core/types.ts";
import {
  createEmptyLedger,
  findBatchViewIndex,
  ledgerToCsv,
  loadLedgerWithSharedEntries,
  saveLedger,
  updateCursor,
  upsertReview,
  type LedgerState,
} from "./core/ledger.ts";
import { RoastTableView } from "./ui/table-view.ts";
import { detailHtml, ledgerListHtml, ledgerSummaryHtml } from "./ui/panels.ts";
import { byId, downloadText } from "./ui/dom.ts";
import type { NavigationTiming } from "./core/metrics.ts";

interface RoastApiSnapshot {
  apiVersion: string;
  profile: SampleProfile;
  sampleCount: number;
  filteredCount: number;
  renderedRowCount: number;
  activeIndex: number;
  activeBatchId: string | null;
  scrollTop: number;
  filters: FilterState;
  ledgerCount: number;
  entries: LedgerState["entries"];
  visibleRows: ReturnType<RoastTableView["getVisibleSnapshot"]>;
  timings: NavigationTiming[];
  firstRenderAtMs: number;
}

interface RoastApi {
  version: string;
  snapshot: () => RoastApiSnapshot;
  waitForReady: () => Promise<void>;
  setSample: (profile: SampleProfile | string) => Promise<RoastApiSnapshot>;
  setFilters: (patch: Partial<FilterState>) => void;
  navigate: (index: number, options?: { focus?: boolean; placement?: "nearest" | "center" | "top" }) => unknown;
  focusRow: (index: number) => void;
  getVisibleRows: () => ReturnType<RoastTableView["getVisibleSnapshot"]>;
  getTimings: () => NavigationTiming[];
  setReviewStatus: (batchId: string, status: ReviewStatus, reviewNote?: string) => boolean;
  openDetail: (index: number) => void;
  closeDetail: () => void;
  openLedger: () => void;
  closeLedger: () => void;
  getLedger: () => LedgerState;
  resetLedger: () => void;
  exportCsv: () => void;
  flush: () => void;
}

declare global {
  interface Window {
    __ROAST_WORKBENCH__?: RoastApi;
    __ROAST__?: RoastApi;
  }
}

const apiVersion = "roast-review-workbench-1.0.0";
const params = new URLSearchParams(window.location.search);
const initialProfile = parseSampleProfile(params.get("sample") ?? params.get("dataset"));
document.documentElement.dataset.sample = initialProfile;

const sampleButtons = [...document.querySelectorAll<HTMLButtonElement>(".sample-switch [data-sample]")];
const filterDate = byId<HTMLSelectElement>("filter-date");
const filterBean = byId<HTMLSelectElement>("filter-bean");
const filterProcess = byId<HTMLSelectElement>("filter-process");
const filterStatus = byId<HTMLSelectElement>("filter-status");
const filterReset = byId<HTMLButtonElement>("filter-reset");
const filterSummary = byId<HTMLElement>("filter-summary");
const rowPosition = byId<HTMLElement>("row-position");
const rowPrev = byId<HTMLButtonElement>("row-prev");
const rowNext = byId<HTMLButtonElement>("row-next");
const tableScroll = byId<HTMLElement>("table-scroll");
const virtualCanvas = byId<HTMLElement>("virtual-canvas");
const rowWindow = byId<HTMLElement>("row-window");
const emptyState = byId<HTMLElement>("empty-state");
const emptyTitle = byId<HTMLElement>("empty-title");
const emptyNote = byId<HTMLElement>("empty-note");
const emptyLoadSingle = byId<HTMLButtonElement>("empty-load-single");
const visibleCount = byId<HTMLElement>("visible-count");
const focusState = byId<HTMLElement>("focus-state");
const readyTiming = byId<HTMLElement>("ready-timing");
const liveRegion = byId<HTMLElement>("live-region");
const ledgerOpenButton = byId<HTMLButtonElement>("ledger-open");
const ledgerCount = byId<HTMLElement>("ledger-count");
const ledgerDialog = byId<HTMLElement>("ledger-dialog");
const ledgerClose = byId<HTMLButtonElement>("ledger-close");
const ledgerScrim = byId<HTMLElement>("ledger-scrim");
const ledgerSummary = byId<HTMLElement>("ledger-summary");
const ledgerList = byId<HTMLElement>("ledger-list");
const ledgerExportCsv = byId<HTMLButtonElement>("ledger-export-csv");
const ledgerExportJson = byId<HTMLButtonElement>("ledger-export-json");
const ledgerClear = byId<HTMLButtonElement>("ledger-clear");
const detailPanel = byId<HTMLElement>("detail-panel");
const detailTitle = byId<HTMLElement>("detail-title");
const detailBody = byId<HTMLElement>("detail-body");
const detailClose = byId<HTMLButtonElement>("detail-close");
const detailScrim = byId<HTMLElement>("detail-scrim");

let dataset = buildDataset(initialProfile);
const persistedLedger = loadLedgerWithSharedEntries(initialProfile, createDefaultFilters());

function filtersFromUrl(searchParams: URLSearchParams): Partial<FilterState> {
  const patch: Partial<FilterState> = {};
  const date = searchParams.get("date");
  const bean = searchParams.get("bean");
  const process = searchParams.get("process");
  const status = searchParams.get("status");
  if (date !== null) patch.date = date;
  if (bean !== null) patch.bean = bean;
  if (process !== null) patch.process = process;
  if (status !== null && (REVIEW_STATUSES.includes(status as ReviewStatus) || status === ALL_FILTER_VALUE)) {
    patch.status = status as FilterState["status"];
  }
  return patch;
}

let filters: FilterState = {
  ...createDefaultFilters(),
  ...(persistedLedger?.filters ?? {}),
  ...filtersFromUrl(params),
};

let ledger: LedgerState = persistedLedger ?? createEmptyLedger(initialProfile, filters);
const statusMap = new Map<string, ReviewStatus>();
Object.values(ledger.entries).forEach((entry) => statusMap.set(entry.batchId, entry.status));
let rows = filterBatches(dataset.batches, filters, statusMap);

let selectedIndex: number | null = null;
let detailStatus: ReviewStatus = "pending";
let detailNote = "";
let returnFocusControl: "row" | "status" | "detail" = "row";
let ledgerSaveTimer: number | undefined;
let resizeFrame = 0;
let resolveReady: () => void = () => undefined;
const readyPromise = new Promise<void>((resolve) => {
  resolveReady = resolve;
});

const table = new RoastTableView(tableScroll, virtualCanvas, rowWindow, {
  onActiveChange: (index) => {
    ledger = updateCursor(ledger, rows, index);
    scheduleLedgerSave();
    updatePositionUi();
    updateFocusUi();
  },
});

function announce(message: string): void {
  liveRegion.textContent = "";
  window.setTimeout(() => {
    liveRegion.textContent = message;
  }, 16);
}

function fillSelect(select: HTMLSelectElement, options: Array<{ value: string; label: string }>, selected: string): void {
  select.replaceChildren();
  for (const option of options) {
    const element = document.createElement("option");
    element.value = option.value;
    element.textContent = option.label;
    select.append(element);
  }
  select.value = options.some((option) => option.value === selected) ? selected : ALL_FILTER_VALUE;
}

function populateFilters(): void {
  fillSelect(
    filterDate,
    [{ value: ALL_FILTER_VALUE, label: "全部日期" }, ...dataset.dates.map((date) => ({ value: date, label: date }))],
    filters.date,
  );
  fillSelect(
    filterBean,
    [
      { value: ALL_FILTER_VALUE, label: "全部豆种" },
      ...dataset.beanOptions.map((bean) => ({ value: bean.name, label: `${bean.name} · ${bean.process}` })),
    ],
    filters.bean,
  );
  fillSelect(
    filterProcess,
    [{ value: ALL_FILTER_VALUE, label: "全部处理法" }, ...dataset.processOptions.map((process) => ({ value: process, label: process }))],
    filters.process,
  );
  fillSelect(
    filterStatus,
    [
      { value: ALL_FILTER_VALUE, label: "全部核对状态" },
      ...REVIEW_STATUSES.map((status) => ({ value: status, label: REVIEW_STATUS_LABELS[status] })),
    ],
    filters.status,
  );
  filters = {
    date: filterDate.value,
    bean: filterBean.value,
    process: filterProcess.value,
    status: filterStatus.value as FilterState["status"],
  };
}

function updateFilterSummary(): void {
  filterSummary.textContent = `当前 ${rows.length.toLocaleString("zh-CN")} 条 / 样本 ${dataset.count.toLocaleString(
    "zh-CN",
  )} 条 · ${SAMPLE_LABELS[dataset.profile]}形态`;
  visibleCount.textContent = `${rows.length.toLocaleString("zh-CN")} 条可导航批次 · DOM 行 ${table.renderedCount}`;
  tableScroll.setAttribute("aria-rowcount", String(rows.length + 1));
}

function updatePositionUi(): void {
  const index = table.currentActiveIndex;
  rowPosition.textContent = rows.length > 0 ? `第 ${index + 1} / ${rows.length.toLocaleString("zh-CN")} 行` : "第 — / 0 行";
}

function updateFocusUi(): void {
  const batch = table.activeBatch;
  focusState.textContent = batch ? `当前可访问行：${batch.id} · ${batch.beanName} · ${batch.process}` : "当前样本没有可导航行";
}

function updateLedgerCount(): void {
  ledgerCount.textContent = String(Object.keys(ledger.entries).length);
}

function flushLedger(): void {
  if (ledgerSaveTimer !== undefined) {
    window.clearTimeout(ledgerSaveTimer);
    ledgerSaveTimer = undefined;
  }
  saveLedger(ledger);
  updateLedgerCount();
}

function scheduleLedgerSave(): void {
  if (ledgerSaveTimer !== undefined) window.clearTimeout(ledgerSaveTimer);
  ledgerSaveTimer = window.setTimeout(flushLedger, 180);
}

function syncUrl(): void {
  const url = new URL(window.location.href);
  url.searchParams.set("sample", dataset.profile);
  if (filters.date !== ALL_FILTER_VALUE) url.searchParams.set("date", filters.date);
  else url.searchParams.delete("date");
  if (filters.bean !== ALL_FILTER_VALUE) url.searchParams.set("bean", filters.bean);
  else url.searchParams.delete("bean");
  if (filters.process !== ALL_FILTER_VALUE) url.searchParams.set("process", filters.process);
  else url.searchParams.delete("process");
  if (filters.status !== ALL_FILTER_VALUE) url.searchParams.set("status", filters.status);
  else url.searchParams.delete("status");
  window.history.replaceState(null, "", url);
}

function renderTableFromFilters(options: { focusIndex?: number; placement?: "nearest" | "center" | "top" } = {}): void {
  rows = filterBatches(dataset.batches, filters, statusMap);
  table.setData(rows, statusMap);
  emptyState.hidden = rows.length > 0;
  if (rows.length === 0) {
    emptyTitle.textContent = dataset.count === 0 ? "当前样本没有批次" : "当前筛选条件下没有批次";
    emptyNote.textContent =
      dataset.count === 0
        ? "空表格仍保留完整列头与键盘语义；可切换到单批次或数千批次样本继续核对。"
        : "可放宽日期、豆种、处理法或核对状态筛选；空结果不会删除样本中的任何批次。";
    tableScroll.removeAttribute("aria-busy");
    updateFilterSummary();
    updatePositionUi();
    updateFocusUi();
    return;
  }
  const requested = options.focusIndex ?? table.currentActiveIndex;
  const index = requested >= 0 && requested < rows.length ? requested : 0;
  table.navigate(index, { focus: options.focusIndex !== undefined, placement: options.placement ?? "top" });
  updateFilterSummary();
  updatePositionUi();
  updateFocusUi();
}

function applyFilters(next: FilterState): void {
  closeDetail(false);
  filters = { ...next };
  ledger = { ...ledger, filters: { ...filters } };
  syncUrl();
  renderTableFromFilters({ focusIndex: 0, placement: "top" });
  scheduleLedgerSave();
  announce(`筛选完成，当前 ${rows.length} 条批次`);
}

async function switchSample(profile: SampleProfile | string): Promise<RoastApiSnapshot> {
  const nextProfile = parseSampleProfile(profile);
  flushLedger();
  dataset = buildDataset(nextProfile);
  document.documentElement.dataset.sample = nextProfile;
  syncSampleButtons(nextProfile);

  const persisted = loadLedgerWithSharedEntries(nextProfile, createDefaultFilters());
  ledger = persisted ?? createEmptyLedger(nextProfile, createDefaultFilters());
  filters = { ...createDefaultFilters() };
  statusMap.clear();
  Object.values(ledger.entries).forEach((entry) => statusMap.set(entry.batchId, entry.status));
  selectedIndex = null;
  closeDetail(false);
  closeLedger(false);

  populateFilters();
  syncUrl();
  rows = filterBatches(dataset.batches, filters, statusMap);
  table.setData(rows, statusMap);
  emptyState.hidden = rows.length > 0;
  const restoredIndex = findBatchViewIndex(rows, ledger.cursorBatchId);
  const initial = restoredIndex >= 0 ? restoredIndex : rows.length > 0 ? 0 : -1;
  if (initial >= 0) {
    table.navigate(initial, { focus: true, placement: restoredIndex >= 0 ? "center" : "top", reason: "sample-restore" });
  }
  updateFilterSummary();
  updatePositionUi();
  updateFocusUi();
  updateLedgerCount();
  renderLedgerDialog();
  announce(`已切换到${SAMPLE_LABELS[nextProfile]}，样本共 ${dataset.count} 批，当前可导航 ${rows.length} 行`);
  await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
  return api.snapshot();
}

function applyReview(batch: RoastBatch, index: number, status: ReviewStatus, reviewNote?: string): void {
  const note = reviewNote ?? (selectedIndex === index ? detailNote : "");
  ledger = upsertReview(ledger, batch, index, status, note);
  statusMap.set(batch.id, status);
  table.setStatus(batch.id, status);
  saveLedger(ledger);
  updateLedgerCount();
  if (ledgerDialog.hidden === false) renderLedgerDialog();
  if (selectedIndex === index) {
    detailStatus = status;
    detailBody.querySelectorAll<HTMLButtonElement>("[data-review-status]").forEach((button) => {
      const selected = button.dataset.reviewStatus === status;
      button.classList.toggle("is-selected", selected);
      button.setAttribute("aria-pressed", String(selected));
    });
    const handoff = detailBody.querySelector<HTMLElement>("#detail-handoff");
    if (handoff) handoff.textContent = `交接起始行：第 ${index + 1} 行（${batch.id}）`;
  }
  announce(`已记录 ${batch.id}：${REVIEW_STATUS_LABELS[status]}，交接起始第 ${index + 1} 行`);
}

function captureReturnFocus(): "row" | "status" | "detail" {
  const active = document.activeElement;
  if (active instanceof HTMLSelectElement && active.classList.contains("status-select")) return "status";
  if (active instanceof HTMLButtonElement && active.classList.contains("detail-button")) return "detail";
  return "row";
}

function openDetail(index: number): void {
  const batch = rows[index];
  if (!batch) return;
  selectedIndex = index;
  const entry = ledger.entries[batch.id];
  detailStatus = entry?.status ?? "pending";
  detailNote = entry?.reviewNote ?? "";
  returnFocusControl = captureReturnFocus();
  detailTitle.textContent = batch.id;
  detailBody.innerHTML = detailHtml(batch, index, detailStatus, detailNote);
  detailPanel.hidden = false;
  detailPanel.classList.add("is-open");
  detailScrim.hidden = false;
  document.body.dataset.detailOpen = "true";
  requestAnimationFrame(() => detailClose.focus({ preventScroll: true }));
  announce(`打开 ${batch.id} 详情，${batch.beanName}，${batch.process}，备注 ${batch.note.length} 字`);
}

function closeDetail(restoreFocus = true): void {
  const previousIndex = selectedIndex;
  detailPanel.hidden = true;
  detailPanel.classList.remove("is-open");
  detailScrim.hidden = true;
  document.body.dataset.detailOpen = "false";
  detailBody.innerHTML = "";
  selectedIndex = null;
  if (restoreFocus && previousIndex !== null && rows[previousIndex]) {
    table.navigate(previousIndex, { focus: false, placement: "nearest", reason: "detail-close" });
    const rowElement = table.getRowElement(previousIndex);
    if (returnFocusControl === "status") rowElement?.querySelector<HTMLSelectElement>(".status-select")?.focus({ preventScroll: true });
    else if (returnFocusControl === "detail") rowElement?.querySelector<HTMLButtonElement>(".detail-button")?.focus({ preventScroll: true });
    else table.focusActive();
  }
}

function renderLedgerDialog(): void {
  ledgerSummary.innerHTML = ledgerSummaryHtml(ledger);
  ledgerList.innerHTML = ledgerListHtml(ledger, rows);
}

function openLedger(): void {
  flushLedger();
  renderLedgerDialog();
  ledgerDialog.hidden = false;
  ledgerScrim.hidden = false;
  document.body.dataset.ledgerOpen = "true";
  requestAnimationFrame(() => ledgerClose.focus({ preventScroll: true }));
}

function closeLedger(restoreFocus = true): void {
  ledgerDialog.hidden = true;
  ledgerScrim.hidden = true;
  document.body.dataset.ledgerOpen = "false";
  if (restoreFocus) ledgerOpenButton.focus({ preventScroll: true });
}

function exportLedgerCsv(): void {
  flushLedger();
  downloadText(`roast-ledger-${dataset.profile}.csv`, ledgerToCsv(ledger), "text/csv;charset=utf-8");
  announce("台账 CSV 已导出");
}

function exportLedgerJson(): void {
  flushLedger();
  downloadText(`roast-ledger-${dataset.profile}.json`, JSON.stringify(ledger, null, 2), "application/json;charset=utf-8");
  announce("台账 JSON 已导出");
}

function resetCurrentLedger(): void {
  const confirmed = window.confirm(`确定清空「${SAMPLE_LABELS[dataset.profile]}」样本的本机台账？批次样本不会被删除。`);
  if (!confirmed) return;
  ledger = createEmptyLedger(dataset.profile, filters);
  statusMap.clear();
  table.setData(rows, statusMap);
  saveLedger(ledger);
  updateLedgerCount();
  renderLedgerDialog();
  announce("当前样本台账已清空");
}

function snapshot(): RoastApiSnapshot {
  return {
    apiVersion,
    profile: dataset.profile,
    sampleCount: dataset.count,
    filteredCount: rows.length,
    renderedRowCount: table.renderedCount,
    activeIndex: table.currentActiveIndex,
    activeBatchId: table.activeBatch?.id ?? null,
    scrollTop: tableScroll.scrollTop,
    filters: { ...filters },
    ledgerCount: Object.keys(ledger.entries).length,
    entries: { ...ledger.entries },
    visibleRows: table.getVisibleSnapshot(),
    timings: table.navigationTimings.map((timing) => ({ ...timing })),
    firstRenderAtMs: Number(document.documentElement.dataset.firstRenderAt ?? 0),
  };
}

const api: RoastApi = {
  version: apiVersion,
  snapshot,
  waitForReady: () => readyPromise,
  setSample: switchSample,
  setFilters: (patch) => applyFilters({ ...filters, ...patch }),
  navigate: (index, options) => table.navigate(index, options),
  focusRow: (index) => table.navigate(index, { focus: true, placement: "center" }),
  getVisibleRows: () => table.getVisibleSnapshot(),
  getTimings: () => table.navigationTimings.map((timing) => ({ ...timing })),
  setReviewStatus: (batchId, status, reviewNote) => {
    const index = rows.findIndex((batch) => batch.id === batchId);
    const batch = rows[index];
    if (index < 0 || !batch) return false;
    applyReview(batch, index, status, reviewNote);
    return true;
  },
  openDetail: (index) => openDetail(index),
  closeDetail: () => closeDetail(),
  openLedger,
  closeLedger: () => closeLedger(),
  getLedger: () => JSON.parse(JSON.stringify(ledger)) as LedgerState,
  resetLedger: resetCurrentLedger,
  exportCsv: exportLedgerCsv,
  flush: () => flushLedger(),
};

window.__ROAST_WORKBENCH__ = api;
window.__ROAST__ = api;

function syncSampleButtons(profile: SampleProfile): void {
  sampleButtons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.sample === profile)));
}

syncSampleButtons(initialProfile);

sampleButtons.forEach((button) => {
  button.addEventListener("click", () => {
    const profile = button.dataset.sample as SampleProfile | undefined;
    if (profile) void switchSample(profile);
  });
});

filterDate.addEventListener("change", () => applyFilters({ ...filters, date: filterDate.value }));
filterBean.addEventListener("change", () => applyFilters({ ...filters, bean: filterBean.value }));
filterProcess.addEventListener("change", () => applyFilters({ ...filters, process: filterProcess.value }));
filterStatus.addEventListener("change", () => applyFilters({ ...filters, status: filterStatus.value as FilterState["status"] }));
filterReset.addEventListener("click", () => {
  const next = createDefaultFilters();
  filterDate.value = next.date;
  filterBean.value = next.bean;
  filterProcess.value = next.process;
  filterStatus.value = next.status;
  applyFilters(next);
});

rowPrev.addEventListener("click", () => table.navigate(table.currentActiveIndex - 1, { reason: "button" }));
rowNext.addEventListener("click", () => table.navigate(table.currentActiveIndex + 1, { reason: "button" }));
emptyLoadSingle.addEventListener("click", () => void switchSample("single"));

tableScroll.addEventListener("keydown", (event) => {
  const target = event.target as HTMLElement | null;
  if (target?.closest("select,textarea,input,button,a")) return;
  const row = target?.closest<HTMLElement>(".roast-row");
  if (!row) return;
  const current = table.currentActiveIndex;
  let next: number | null = null;
  switch (event.key) {
    case "ArrowDown":
      next = current + 1;
      break;
    case "ArrowUp":
      next = current - 1;
      break;
    case "Home":
      next = 0;
      break;
    case "End":
      next = rows.length - 1;
      break;
    case "PageDown":
      next = current + table.getVisibleRowCount() - 1;
      break;
    case "PageUp":
      next = current - table.getVisibleRowCount() + 1;
      break;
    case "Enter":
    case " ":
      event.preventDefault();
      if (current >= 0) openDetail(current);
      return;
    case "Escape":
      closeDetail();
      closeLedger();
      return;
    default:
      return;
  }
  event.preventDefault();
  table.navigate(next, { keyAt: event.timeStamp, reason: "keyboard" });
});

rowWindow.addEventListener("click", (event) => {
  const target = event.target as Element | null;
  const rowElement = target?.closest<HTMLElement>(".roast-row");
  if (!rowElement) return;
  const index = Number(rowElement.dataset.rowIndex);
  const action = target?.closest<HTMLElement>("[data-action]");
  if (action?.dataset.action === "detail") {
    openDetail(index);
    return;
  }
  if (target?.closest("select,button,input,textarea,a")) return;
  openDetail(index);
});

rowWindow.addEventListener("change", (event) => {
  const select = (event.target as Element | null)?.closest<HTMLSelectElement>('select[data-action="status"]');
  if (!select) return;
  const index = Number(select.dataset.rowIndex);
  const batch = rows[index];
  if (batch) applyReview(batch, index, select.value as ReviewStatus);
});

detailClose.addEventListener("click", () => closeDetail());
detailScrim.addEventListener("click", () => closeDetail());
detailBody.addEventListener("click", (event) => {
  const target = event.target as Element | null;
  const statusButton = target?.closest<HTMLButtonElement>("[data-review-status]");
  if (statusButton && selectedIndex !== null) {
    const batch = rows[selectedIndex];
    const status = statusButton.dataset.reviewStatus as ReviewStatus;
    if (batch) applyReview(batch, selectedIndex, status);
    return;
  }
  if (target?.closest("#save-and-next") && selectedIndex !== null) {
    const currentIndex = selectedIndex;
    const batch = rows[currentIndex];
    if (batch) applyReview(batch, currentIndex, detailStatus, detailNote);
    const nextIndex = currentIndex + 1;
    if (nextIndex < rows.length) {
      table.navigate(nextIndex, { focus: false, placement: "nearest", reason: "detail-next" });
      openDetail(nextIndex);
    } else {
      closeDetail();
      announce("已是本筛选视图最后一批，台账已保存交接位置");
    }
    return;
  }
  if (target?.closest("#detail-close-inline")) closeDetail();
});
detailBody.addEventListener("input", (event) => {
  const textarea = event.target as HTMLTextAreaElement | null;
  if (!textarea || textarea.id !== "review-note-input" || selectedIndex === null) return;
  detailNote = textarea.value;
  const batch = rows[selectedIndex];
  const entry = batch ? ledger.entries[batch.id] : undefined;
  if (entry) {
    entry.reviewNote = detailNote;
    scheduleLedgerSave();
  }
});

ledgerOpenButton.addEventListener("click", openLedger);
ledgerClose.addEventListener("click", () => closeLedger());
ledgerScrim.addEventListener("click", () => closeLedger());
ledgerExportCsv.addEventListener("click", exportLedgerCsv);
ledgerExportJson.addEventListener("click", exportLedgerJson);
ledgerClear.addEventListener("click", resetCurrentLedger);
ledgerList.addEventListener("click", (event) => {
  const button = (event.target as Element | null)?.closest<HTMLButtonElement>("[data-locate-id]");
  if (!button?.dataset.locateId) return;
  const index = findBatchViewIndex(rows, button.dataset.locateId);
  if (index < 0) return;
  closeLedger(false);
  table.navigate(index, { focus: true, placement: "center", reason: "ledger-locate" });
  updatePositionUi();
  updateFocusUi();
  announce(`已定位台账批次 ${button.dataset.locateId}，当前第 ${index + 1} 行`);
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (!ledgerDialog.hidden) closeLedger();
  else if (!detailPanel.hidden) closeDetail();
});

window.addEventListener("resize", () => {
  if (resizeFrame) cancelAnimationFrame(resizeFrame);
  resizeFrame = requestAnimationFrame(() => {
    document.documentElement.dataset.viewport = window.innerWidth <= 1100 ? "tablet" : "desktop";
    table.setViewportWidth(window.innerWidth);
    updatePositionUi();
    updateFocusUi();
  });
});

window.addEventListener("pagehide", flushLedger);

populateFilters();
updateLedgerCount();
renderLedgerDialog();

const urlRow = Number(params.get("row"));
const urlBatch = params.get("batch");
let initialIndex = -1;
if (urlBatch) initialIndex = findBatchViewIndex(rows, urlBatch);
if (initialIndex < 0 && Number.isFinite(urlRow) && urlRow > 0) initialIndex = Math.min(rows.length - 1, Math.trunc(urlRow) - 1);
if (initialIndex < 0) initialIndex = findBatchViewIndex(rows, ledger.cursorBatchId);
if (initialIndex < 0 && rows.length > 0) initialIndex = 0;

table.setData(rows, statusMap);
emptyState.hidden = rows.length > 0;
if (rows.length === 0) {
  emptyTitle.textContent = dataset.count === 0 ? "当前样本没有批次" : "当前筛选条件下没有批次";
  emptyNote.textContent = "空表格仍保留完整列头与键盘语义；可切换到单批次或数千批次样本继续核对。";
}
if (initialIndex >= 0) {
  table.navigate(initialIndex, {
    focus: true,
    placement: initialIndex === 0 ? "top" : "center",
    reason: "initial",
  });
}
updateFilterSummary();
updatePositionUi();
updateFocusUi();
syncUrl();

const readyAt = performance.now();
document.documentElement.dataset.viewport = window.innerWidth <= 1100 ? "tablet" : "desktop";
document.documentElement.dataset.firstRenderAt = readyAt.toFixed(2);
document.documentElement.dataset.appReady = "true";
readyTiming.textContent = `表格可交互 ${readyAt.toFixed(0)} ms`;
resolveReady();

if (import.meta.env.DEV) {
  console.info(`[roast-workbench] ready in ${readyAt.toFixed(1)} ms`, snapshot());
}
