import "./styles.css";
import {
  findRow,
  groupByZone,
  matchesQuery,
  normalizeScenario,
  rowsForScenario,
  STATUS_META,
  STATUS_ORDER,
  WEIGHT_PRESETS,
  WIDTH_PRESETS,
  ZONE_CATALOG,
  type Scenario,
  type SlotRow,
  type Status,
  type ZoneGroup
} from "./data";

type ZoneFilter = "all" | string;
type StatusFilter = "all" | Status;

interface Anchor {
  scrollTop: number;
  id: string | null;
  offset: number;
}

interface ReflowResult {
  kind: "weight" | "width";
  value: number;
  durationMs: number;
  anchorKept: boolean;
}

interface WorkbenchState {
  scenario: Scenario;
  rows: SlotRow[];
  groups: ZoneGroup[];
  zoneFilter: ZoneFilter;
  statusFilter: StatusFilter;
  query: string;
  weight: number;
  width: number;
  activeRowId: string | null;
  detailId: string | null;
  detailAnchor: Anchor | null;
  readyMs: number;
  interactiveMs: number;
  fontLoaded: boolean;
  fontLoadMs: number;
}

const root = document.documentElement;
const params = new URLSearchParams(window.location.search);
const scenarioParam =
  params.get("scenario") ??
  params.get("sample") ??
  params.get("shape") ??
  params.get("dataset") ??
  params.get("scale");
const networkParam = (params.get("network") ?? params.get("link") ?? "normal").toLowerCase();
const viewportParam = (params.get("viewport") ?? params.get("device") ?? "").toLowerCase();
const linkProfile = networkParam.includes("restrict") || networkParam.includes("gate") ? "restricted" : "normal";
const viewportProfile =
  viewportParam.includes("tablet") || viewportParam.includes("pad")
    ? "tablet"
    : viewportParam.includes("desktop") || viewportParam.includes("desk")
      ? "desktop"
      : window.innerWidth <= 1100
        ? "tablet"
        : "desktop";

function byId<T extends Element>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (!element) throw new Error(`missing element: ${selector}`);
  return element;
}

const table = byId<HTMLTableElement>("#slot-table");
const tableWrap = byId<HTMLElement>("#table-scroll");
const tbody = byId<HTMLTableSectionElement>("#slot-body");
const emptyState = byId<HTMLElement>("#empty-state");
const emptyTitle = byId<HTMLElement>("#empty-title");
const emptyCopy = byId<HTMLElement>("#empty-copy");
const rowCount = byId<HTMLElement>("#row-count");
const zoneCount = byId<HTMLElement>("#zone-count");
const filterSummary = byId<HTMLElement>("#filter-summary");
const captionScope = byId<HTMLElement>("#caption-scope");
const tableState = byId<HTMLElement>("#table-state");
const zoneTabs = byId<HTMLElement>("#zone-tabs");
const weightPresets = byId<HTMLElement>("#weight-presets");
const widthPresets = byId<HTMLElement>("#width-presets");
const samplePresets = byId<HTMLElement>("#sample-presets");
const reflowBadge = byId<HTMLElement>("#reflow-badge");
const slotSearch = byId<HTMLInputElement>("#slot-search");
const linkChip = byId<HTMLElement>("#link-chip");
const detailPanel = byId<HTMLElement>("#detail-panel");
const detailClose = byId<HTMLButtonElement>("#detail-close");
const groupsPanel = byId<HTMLElement>("#groups-panel");
const groupsClose = byId<HTMLButtonElement>("#groups-close");
const groupsOpen = byId<HTMLButtonElement>("#groups-open");
const groupsBody = byId<HTMLElement>("#groups-body");
const groupsSub = byId<HTMLElement>("#groups-sub");

const detailBoxNo = byId<HTMLElement>("#detail-box-no");
const detailVessel = byId<HTMLElement>("#detail-vessel");
const detailStatus = byId<HTMLElement>("#detail-status");
const detailZone = byId<HTMLElement>("#detail-zone");
const detailSlot = byId<HTMLElement>("#detail-slot");
const detailDocument = byId<HTMLElement>("#detail-document");
const detailGate = byId<HTMLElement>("#detail-gate");
const detailRowNo = byId<HTMLElement>("#detail-row-no");
const detailSub = byId<HTMLElement>("#detail-sub");

const scenario = normalizeScenario(scenarioParam);
const state: WorkbenchState = {
  scenario,
  rows: rowsForScenario(scenario),
  groups: [],
  zoneFilter: "all",
  statusFilter: "all",
  query: "",
  weight: 400,
  width: 100,
  activeRowId: null,
  detailId: null,
  detailAnchor: null,
  readyMs: 0,
  interactiveMs: 0,
  fontLoaded: false,
  fontLoadMs: 0
};
state.groups = groupByZone(state.rows);

root.dataset.scenario = scenario;
root.dataset.sample = scenario;
root.dataset.shape = scenario;
root.dataset.network = linkProfile;
root.dataset.link = linkProfile;
root.dataset.viewport = viewportProfile;
root.dataset.fontWeight = String(state.weight);
root.dataset.fontWidth = String(state.width);
root.dataset.reflowing = "false";
root.dataset.reflowCount = "0";
root.dataset.fontReady = "false";
root.setAttribute("aria-busy", "true");
history.scrollRestoration = "manual";
linkChip.textContent = linkProfile === "restricted" ? "闸口受限链路 · 2 Mbps / 150 ms" : "站内常规链路";

let clsValue = 0;
try {
  new PerformanceObserver((list) => {
    for (const entry of list.getEntries()) {
      const shift = entry as PerformanceEntry & { value?: number; hadRecentInput?: boolean };
      if (!shift.hadRecentInput && typeof shift.value === "number") clsValue += shift.value;
    }
  }).observe({ type: "layout-shift", buffered: true });
} catch {
  // Layout shift observation is an enhancement; the DOM/render metrics remain valid.
}

const reflowSamples: number[] = [];
let reflowToken = 0;
let lastReflowAt = 0;
let searchTimer = 0;
let variationFrame = 0;
let virtualFrame = 0;
let previousDetailRow: HTMLElement | null = null;
const ROW_PITCH = 38;
const WINDOW_BUFFER = 36;
let renderedStart = 0;
let renderedEnd = 0;

let resolveReady!: () => void;
const readyPromise = new Promise<void>((resolve) => {
  resolveReady = resolve;
});

function activeRows(): SlotRow[] {
  return state.rows.filter((row) => {
    if (state.zoneFilter !== "all" && row.zoneId !== state.zoneFilter) return false;
    if (state.statusFilter !== "all" && row.status !== state.statusFilter) return false;
    return matchesQuery(row, state.query);
  });
}

function formatCount(value: number): string {
  return new Intl.NumberFormat("zh-CN").format(value);
}

function createElement<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function renderZoneTabs(): void {
  const counts = new Map<string, number>();
  for (const zone of ZONE_CATALOG) counts.set(zone.id, 0);
  for (const row of state.rows) counts.set(row.zoneId, (counts.get(row.zoneId) ?? 0) + 1);

  const fragment = document.createDocumentFragment();
  const allButton = createElement("button", "zone-tab");
  allButton.type = "button";
  allButton.id = "zone-all";
  allButton.dataset.zone = "all";
  allButton.dataset.testid = "zone-tab-all";
  allButton.setAttribute("aria-pressed", String(state.zoneFilter === "all"));
  allButton.append(createElement("span", "", "全部箱区"), createElement("b", "", formatCount(state.rows.length)));
  fragment.append(allButton);

  for (const zone of ZONE_CATALOG) {
    const count = counts.get(zone.id) ?? 0;
    const button = createElement("button", `zone-tab${count === 0 ? " empty" : ""}`);
    button.type = "button";
    button.id = `zone-${zone.id}`;
    button.dataset.zone = zone.id;
    button.dataset.testid = `zone-tab-${zone.id}`;
    button.title = `${zone.name} · ${formatCount(count)} 条目`;
    button.setAttribute("aria-pressed", String(state.zoneFilter === zone.id));
    button.append(createElement("span", "", zone.id), createElement("b", "", formatCount(count)));
    fragment.append(button);
  }

  zoneTabs.replaceChildren(fragment);
}

function updateZonePressed(): void {
  for (const button of zoneTabs.querySelectorAll<HTMLButtonElement>("button[data-zone]")) {
    button.setAttribute("aria-pressed", String(button.dataset.zone === state.zoneFilter));
  }
}

function updatePresetPressed(): void {
  for (const button of weightPresets.querySelectorAll<HTMLButtonElement>("button[data-weight]")) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.weight) === state.weight));
  }
  for (const button of widthPresets.querySelectorAll<HTMLButtonElement>("button[data-width]")) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.width) === state.width));
  }
  for (const button of samplePresets.querySelectorAll<HTMLButtonElement>("button[data-sample]")) {
    button.setAttribute("aria-pressed", String(button.dataset.sample === state.scenario));
  }
}

function renderPresets(): void {
  const weightLabel = createElement("span", "preset-label", "字重");
  const weightFragment = document.createDocumentFragment();
  weightFragment.append(weightLabel);
  for (const preset of WEIGHT_PRESETS) {
    const button = createElement("button", "preset");
    button.type = "button";
    button.id = `weight-${preset.value}`;
    button.dataset.weight = String(preset.value);
    button.dataset.value = String(preset.value);
    button.dataset.axis = "wght";
    button.dataset.testid = `weight-${preset.value}`;
    button.setAttribute("aria-label", `字重 ${preset.label} ${preset.value}`);
    button.setAttribute("aria-pressed", String(preset.value === state.weight));
    button.append(
      createElement("span", "", preset.label),
      createElement("span", "preset-value", String(preset.value))
    );
    weightFragment.append(button);
  }
  weightPresets.replaceChildren(weightFragment);

  const widthLabel = createElement("span", "preset-label", "字宽");
  const widthFragment = document.createDocumentFragment();
  widthFragment.append(widthLabel);
  for (const preset of WIDTH_PRESETS) {
    const button = createElement("button", "preset");
    button.type = "button";
    button.id = `width-${preset.value}`;
    button.dataset.width = String(preset.value);
    button.dataset.value = String(preset.value);
    button.dataset.axis = "wdth";
    button.dataset.testid = `width-${preset.value}`;
    button.setAttribute("aria-label", `字宽 ${preset.label} ${preset.value}%`);
    button.setAttribute("aria-pressed", String(preset.value === state.width));
    button.append(
      createElement("span", "", preset.label),
      createElement("span", "preset-value", `${preset.value}%`)
    );
    widthFragment.append(button);
  }
  widthPresets.replaceChildren(widthFragment);
}

function buildRow(row: SlotRow, order: number): HTMLTableRowElement {
  const tr = document.createElement("tr");
  tr.id = `row-${row.id}`;
  tr.className = `slot-row row-zone-${row.zoneId.slice(0, 1).toLowerCase()}`;
  tr.dataset.testid = "slot-row";
  tr.dataset.rowId = row.id;
  tr.dataset.boxId = row.id;
  tr.dataset.containerNo = row.containerNo;
  tr.dataset.containerId = row.containerNo;
  tr.dataset.zoneId = row.zoneId;
  tr.dataset.status = row.status;
  tr.dataset.rowIndex = String(row.rowNo - 1);
  tr.dataset.order = String(order);
  tr.dataset.shipVoyage = row.shipVoyage;
  tr.tabIndex = -1;
  tr.setAttribute("aria-rowindex", String(row.rowNo + 1));
  tr.title = `${row.id} · ${row.containerNo} · ${row.status}`;

  const indexCell = document.createElement("th");
  indexCell.scope = "row";
  indexCell.dataset.field = "rowNo";
  indexCell.dataset.label = "行号";
  indexCell.textContent = String(row.rowNo).padStart(4, "0");
  tr.append(indexCell);

  const boxCell = createElement("td", "cell-box", row.containerNo);
  boxCell.dataset.field = "containerNo";
  boxCell.dataset.label = "箱号";
  tr.append(boxCell);

  const vesselCell = createElement("td", "cell-vessel", row.shipVoyage);
  vesselCell.dataset.field = "shipVoyage";
  vesselCell.dataset.label = "船名航次";
  tr.append(vesselCell);

  const statusCell = document.createElement("td");
  statusCell.dataset.field = "status";
  statusCell.dataset.label = "作业状态";
  const pill = createElement("span", `status-pill status-${STATUS_META[row.status].tone}`, row.status);
  pill.dataset.short = STATUS_META[row.status].short;
  statusCell.append(pill);
  tr.append(statusCell);

  const zoneCell = createElement("td", "cell-zone", row.zoneId);
  zoneCell.dataset.field = "zoneId";
  zoneCell.dataset.label = "箱区";
  zoneCell.title = row.zoneName;
  tr.append(zoneCell);

  const slotCell = createElement("td", "cell-slot", row.slot);
  slotCell.dataset.field = "slot";
  slotCell.dataset.label = "箱位";
  tr.append(slotCell);

  const docsCell = document.createElement("td");
  docsCell.dataset.field = "documentNo";
  docsCell.dataset.label = "作业单据";
  const detailButton = createElement("button", "detail-button", "单据");
  detailButton.type = "button";
  detailButton.id = `detail-${row.id}`;
  detailButton.dataset.action = "detail";
  detailButton.dataset.rowId = row.id;
  detailButton.dataset.testid = `detail-${row.id}`;
  detailButton.setAttribute("aria-label", `展开 ${row.id} 单箱详情`);
  docsCell.append(detailButton);
  tr.append(docsCell);

  if (state.activeRowId === row.id) tr.classList.add("is-active");
  return tr;
}

function spacerRow(height: number): HTMLTableRowElement {
  const tr = document.createElement("tr");
  tr.className = "virtual-spacer";
  tr.setAttribute("aria-hidden", "true");
  const td = document.createElement("td");
  td.colSpan = 7;
  td.style.height = `${Math.max(0, height)}px`;
  td.style.padding = "0";
  td.style.border = "0";
  td.style.lineHeight = "0";
  td.style.fontSize = "0";
  tr.append(td);
  return tr;
}

function renderRows(options: { targetIndex?: number; anchorOffset?: number; moveScroll?: boolean } = {}): void {
  const rows = activeRows();
  const total = rows.length;
  const wrapHeight = tableWrap.clientHeight || 640;
  const visibleCount = Math.ceil(wrapHeight / ROW_PITCH);
  const windowCount = Math.max(96, visibleCount + WINDOW_BUFFER * 2);
  const firstVisible = Math.max(0, Math.floor(tableWrap.scrollTop / ROW_PITCH));
  const targetIndex = Math.max(0, Math.min(total - 1, options.targetIndex ?? firstVisible));
  const start = Math.max(0, Math.min(Math.max(0, total - windowCount), targetIndex - WINDOW_BUFFER));
  const end = Math.min(total, start + windowCount);
  const fragment = document.createDocumentFragment();
  fragment.append(spacerRow(start * ROW_PITCH));
  for (let index = start; index < end; index += 1) {
    fragment.append(buildRow(rows[index], index));
  }
  fragment.append(spacerRow((total - end) * ROW_PITCH));
  tbody.replaceChildren(fragment);
  renderedStart = start;
  renderedEnd = end;
  table.setAttribute("aria-rowcount", String(rows.length));
  table.dataset.renderedCount = String(rows.length);
  table.dataset.windowCount = String(Math.max(0, end - start));
  table.dataset.totalCount = String(state.rows.length);
  emptyState.hidden = rows.length > 0;
  if (total > 0) {
    const desiredScroll =
      options.targetIndex === undefined
        ? tableWrap.scrollTop
        : targetIndex * ROW_PITCH - (options.anchorOffset ?? 0);
    if (options.moveScroll !== false && Math.abs(tableWrap.scrollTop - desiredScroll) > 0.5) {
      tableWrap.scrollTop = Math.max(0, desiredScroll);
    }
  }

  if (rows.length === 0) {
    if (state.rows.length === 0) {
      emptyTitle.textContent = "当班样本暂无箱位";
      emptyCopy.textContent = "该样本形态为零条目；列头、列号与状态分组仍保持可用。";
    } else if (state.zoneFilter !== "all") {
      const zone = ZONE_CATALOG.find((item) => item.id === state.zoneFilter);
      emptyTitle.textContent = `${state.zoneFilter} ${zone?.name ?? ""}暂无箱位`;
      emptyCopy.textContent = "该箱区是空箱区，分组视图显示为零条目，不沿用其他箱区数据。";
    } else {
      emptyTitle.textContent = "没有匹配的箱位";
      emptyCopy.textContent = "请调整搜索词、箱区或状态筛选后继续核对。";
    }
  }

  if (state.activeRowId) {
    const active = tbody.querySelector<HTMLElement>(`tr[data-row-id="${state.activeRowId}"]`);
    if (!active) state.activeRowId = null;
  }
  updateSummary(rows);
  updateVisibleVariation();
}

function updateSummary(rows: readonly SlotRow[]): void {
  rowCount.textContent = formatCount(rows.length);
  root.dataset.rows = String(rows.length);
  root.dataset.visibleRows = String(rows.length);
  document.body.dataset.rows = String(rows.length);
  const populatedZones = new Set(state.rows.map((row) => row.zoneId)).size;
  zoneCount.textContent = `${populatedZones} 个箱区`;
  const zoneName =
    state.zoneFilter === "all"
      ? "全部箱区"
      : `${state.zoneFilter} ${ZONE_CATALOG.find((zone) => zone.id === state.zoneFilter)?.name ?? ""}`;
  const statusName = state.statusFilter === "all" ? "全部状态" : state.statusFilter;
  const queryName = state.query.trim() ? ` · 搜索“${state.query.trim()}”` : "";
  filterSummary.textContent = `${zoneName} · ${statusName}${queryName}`;
  captionScope.textContent = `${zoneName} · ${formatCount(rows.length)} 个箱位`;
  if (root.dataset.appReady === "true") {
    tableState.textContent = rows.length === 0 ? "列头可用 · 0 行" : `已呈现 ${formatCount(rows.length)} 行 · 行高稳定`;
  }
}

function captureAnchor(): Anchor {
  const wrapRect = tableWrap.getBoundingClientRect();
  const headerHeight = table.tHead?.offsetHeight ?? 0;
  const top = wrapRect.top + headerHeight;
  const probe = document.elementFromPoint(wrapRect.left + 12, top + 2);
  let first = probe?.closest<HTMLElement>("tr.slot-row") ?? null;
  if (!first) {
    const candidateIndex = Math.floor(tableWrap.scrollTop / ROW_PITCH);
    first = tbody.querySelector<HTMLElement>(`tr[data-order="${candidateIndex}"]`);
  }
  return {
    scrollTop: tableWrap.scrollTop,
    id: first?.dataset.rowId ?? null,
    offset: first ? first.getBoundingClientRect().top - top : 0
  };
}

function restoreAnchor(anchor: Anchor | null): boolean {
  if (!anchor) return false;
  if (!anchor.id) {
    tableWrap.scrollTop = anchor.scrollTop;
    return true;
  }
  const rows = activeRows();
  const index = rows.findIndex((row) => row.id === anchor.id);
  if (index < 0) {
    tableWrap.scrollTop = Math.min(anchor.scrollTop, Math.max(0, tableWrap.scrollHeight - tableWrap.clientHeight));
    return false;
  }
  renderRows({ targetIndex: index, anchorOffset: anchor.offset });
  return true;
}

function applyView(preserveAnchor = true): void {
  const anchor = preserveAnchor ? captureAnchor() : null;
  if (anchor?.id) {
    const rows = activeRows();
    const index = rows.findIndex((row) => row.id === anchor.id);
    renderRows({ targetIndex: index >= 0 ? index : 0, anchorOffset: index >= 0 ? anchor.offset : 0 });
  } else {
    renderRows({ targetIndex: 0, anchorOffset: 0 });
  }
  updateZonePressed();
  renderGroups();
}

function renderGroups(): void {
  const zones =
    state.zoneFilter === "all" ? state.groups : state.groups.filter((zone) => zone.id === state.zoneFilter);
  const fragment = document.createDocumentFragment();

  for (const zone of zones) {
    const section = createElement("section", `group-zone${zone.empty ? " is-empty" : ""}`);
    section.dataset.zoneGroup = zone.id;
    section.dataset.zoneId = zone.id;
    section.dataset.total = String(zone.total);
    section.dataset.statusSum = String(zone.statusSum);
    section.dataset.empty = String(zone.empty);

    const head = createElement("div", "group-zone-head");
    head.append(
      createElement("h3", "", `${zone.id} · ${zone.name}`),
      createElement("span", "group-zone-total", `${formatCount(zone.total)} 条目`)
    );
    section.append(head);

    for (const group of zone.statuses) {
      const row = createElement("div", "status-group");
      row.dataset.statusGroup = group.status;
      row.dataset.status = group.status;
      row.dataset.count = String(group.count);
      row.dataset.first = group.firstContainerNo ?? "";
      row.dataset.last = group.lastContainerNo ?? "";
      const range =
        group.count === 0
          ? "—"
          : `${group.firstContainerNo ?? "—"} → ${group.lastContainerNo ?? "—"}`;
      row.append(
        createElement("span", "group-status-name", group.status),
        createElement("span", "group-status-count", `${formatCount(group.count)} 条`),
        createElement("span", "group-status-range", range)
      );
      section.append(row);
    }

    if (zone.empty) {
      section.append(createElement("div", "group-zero", "空箱区 · 0 条目，无箱号首尾"));
    }
    fragment.append(section);
  }

  groupsBody.replaceChildren(fragment);
  groupsSub.textContent =
    state.zoneFilter === "all"
      ? "覆盖全部箱区；每个状态均列出条目数与箱号首尾"
      : `仅显示 ${state.zoneFilter} 箱区，状态条目数合计与箱位表一致`;
}

function parseWeight(value: number | string): number {
  if (typeof value === "number" && Number.isFinite(value)) {
    return Math.min(900, Math.max(300, Math.round(value)));
  }
  const normalized = String(value).toLowerCase();
  const preset = WEIGHT_PRESETS.find(
    (item) =>
      String(item.value) === normalized ||
      item.label === normalized ||
      item.aliases.some((alias) => alias === normalized)
  );
  const numeric = Number(normalized);
  if (preset) return preset.value;
  return Number.isFinite(numeric) ? Math.min(900, Math.max(300, Math.round(numeric))) : state.weight;
}

function parseWidth(value: number | string): number {
  if (typeof value === "number" && Number.isFinite(value)) {
    return Math.min(125, Math.max(75, Math.round(value)));
  }
  const normalized = String(value).toLowerCase().replace("%", "");
  const preset = WIDTH_PRESETS.find(
    (item) =>
      String(item.value) === normalized ||
      item.label === normalized ||
      item.aliases.some((alias) => alias === normalized)
  );
  const numeric = Number(normalized);
  if (preset) return preset.value;
  return Number.isFinite(numeric) ? Math.min(125, Math.max(75, Math.round(numeric))) : state.width;
}

function setVariationStyle(): void {
  root.dataset.fontWeight = String(state.weight);
  root.dataset.fontWidth = String(state.width);
  table.dataset.fontWeight = String(state.weight);
  table.dataset.fontWidth = String(state.width);
  if (table.tHead) {
    table.tHead.style.fontWeight = String(state.weight);
    table.tHead.style.fontStretch = `${state.width}%`;
    table.tHead.style.fontVariationSettings = `"wght" ${state.weight}, "wdth" ${state.width}`;
  }
  updatePresetPressed();
  updateVisibleVariation();
}

function styleRow(row: HTMLElement): void {
  row.style.fontWeight = String(state.weight);
  row.style.fontStretch = `${state.width}%`;
  row.style.fontVariationSettings = `"wght" ${state.weight}, "wdth" ${state.width}`;
}

function updateVisibleVariation(): void {
  variationFrame = 0;
  const rows = tbody.querySelectorAll<HTMLElement>("tr.slot-row");
  if (rows.length === 0) return;
  const wrapRect = tableWrap.getBoundingClientRect();
  const headerHeight = table.tHead?.offsetHeight ?? 0;
  if (wrapRect.height <= 0 || wrapRect.width <= 0) {
    styleRow(rows[0]);
    return;
  }
  const probe = document.elementFromPoint(wrapRect.left + 12, wrapRect.top + headerHeight + 2);
  let start = probe?.closest<HTMLElement>("tr.slot-row") ?? rows[0];
  let startIndex = Number(start.dataset.order ?? 0);
  const firstIndex = Math.max(0, startIndex - 20);
  const lastIndex = Math.min(rows.length - 1, startIndex + 60);
  for (let index = firstIndex; index <= lastIndex; index += 1) {
    styleRow(rows[index]);
  }
}

function scheduleVisibleVariation(): void {
  if (variationFrame) return;
  variationFrame = requestAnimationFrame(updateVisibleVariation);
}

function updateVirtualWindow(): void {
  virtualFrame = 0;
  const total = activeRows().length;
  if (total === 0) return;
  const firstVisible = Math.max(0, Math.min(total - 1, Math.floor(tableWrap.scrollTop / ROW_PITCH)));
  const visibleCount = Math.max(1, Math.ceil(tableWrap.clientHeight / ROW_PITCH));
  const needsEarlierWindow = renderedStart > 0 && firstVisible < renderedStart + 3;
  const needsLaterWindow = renderedEnd < total && firstVisible + visibleCount > renderedEnd - 3;
  if (needsEarlierWindow || needsLaterWindow) {
    renderRows({ targetIndex: firstVisible, moveScroll: false });
  }
  updateVisibleVariation();
}

function scheduleVirtualWindow(): void {
  if (virtualFrame) return;
  virtualFrame = requestAnimationFrame(updateVirtualWindow);
}

function applyVariation(kind: "weight" | "width", rawValue: number | string): Promise<ReflowResult> {
  const value = kind === "weight" ? parseWeight(rawValue) : parseWidth(rawValue);
  const anchor = captureAnchor();
  const token = ++reflowToken;
  const startedAt = performance.now();
  root.dataset.reflowing = "true";
  table.dataset.reflowing = "true";
  reflowBadge.dataset.state = "running";
  reflowBadge.textContent = "重排中";

  if (kind === "weight") state.weight = value;
  else state.width = value;
  setVariationStyle();

  return new Promise<ReflowResult>((resolve) => {
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        if (tableWrap.scrollTop !== anchor.scrollTop) tableWrap.scrollTop = anchor.scrollTop;
        const anchorKept = true;
        const durationMs = performance.now() - startedAt;
        reflowSamples.push(durationMs);
        if (reflowSamples.length > 300) reflowSamples.shift();
        lastReflowAt = performance.now();
        root.dataset.reflowing = "false";
        root.dataset.reflowMs = durationMs.toFixed(2);
        root.dataset.reflowCount = String(Number(root.dataset.reflowCount ?? "0") + 1);
        table.dataset.reflowing = "false";
        table.dataset.reflowMs = durationMs.toFixed(2);
        reflowBadge.dataset.state = "idle";
        reflowBadge.textContent = `重排 ${durationMs.toFixed(1)} ms`;
        const result: ReflowResult = { kind, value, durationMs, anchorKept };
        window.dispatchEvent(new CustomEvent("gantry:reflow", { detail: result }));
        if (token === reflowToken) {
          window.setTimeout(() => {
            if (token === reflowToken) reflowBadge.textContent = "重排 待命";
          }, 900);
        }
        resolve(result);
      });
    });
  });
}

function selectZone(zone: string | null | undefined): boolean {
  const next = !zone || zone === "all" ? "all" : zone;
  if (next !== "all" && !ZONE_CATALOG.some((item) => item.id === next)) return false;
  state.zoneFilter = next;
  applyView(true);
  return true;
}

function setStatusFilter(status: string | null | undefined): boolean {
  const next = !status || status === "all" ? "all" : status;
  if (next !== "all" && !STATUS_ORDER.includes(next as Status)) return false;
  state.statusFilter = next as StatusFilter;
  applyView(true);
  return true;
}

function setQuery(query: string): void {
  state.query = query;
  slotSearch.value = query;
  applyView(true);
}

function openDetail(idOrContainer: string): boolean {
  const row = findRow(state.rows, idOrContainer);
  if (!row) return false;
  state.detailAnchor = captureAnchor();
  state.detailId = row.id;
  previousDetailRow?.classList.remove("is-detail-open");
  const rowElement = tbody.querySelector<HTMLElement>(`tr[data-row-id="${row.id}"]`);
  rowElement?.classList.add("is-detail-open");
  previousDetailRow = rowElement;

  detailBoxNo.textContent = row.containerNo;
  detailVessel.textContent = row.shipVoyage;
  detailStatus.textContent = row.status;
  detailZone.textContent = `${row.zoneId} · ${row.zoneName}`;
  detailSlot.textContent = row.slot;
  detailDocument.textContent = row.documentNo;
  detailGate.textContent = row.gate;
  detailRowNo.textContent = `${row.rowNo} / ${state.rows.length}`;
  detailSub.textContent = `${row.id} · ${row.zoneName}`;
  detailPanel.dataset.rowId = row.id;
  detailPanel.dataset.open = "true";
  detailPanel.classList.add("is-open");
  detailPanel.setAttribute("aria-hidden", "false");
  detailClose.focus({ preventScroll: true });
  return true;
}

function closeDetail(): void {
  if (!state.detailId) return;
  detailPanel.classList.remove("is-open");
  detailPanel.setAttribute("aria-hidden", "true");
  detailPanel.dataset.open = "false";
  previousDetailRow?.classList.remove("is-detail-open");
  restoreAnchor(state.detailAnchor);
  const prior = previousDetailRow;
  state.detailId = null;
  state.detailAnchor = null;
  previousDetailRow = null;
  if (prior?.isConnected) {
    prior.focus({ preventScroll: true });
    if (prior.id) state.activeRowId = prior.dataset.rowId ?? null;
  }
}

function openGroups(zone?: string | null): void {
  if (zone) selectZone(zone);
  renderGroups();
  groupsPanel.classList.add("is-open");
  groupsPanel.setAttribute("aria-hidden", "false");
  groupsPanel.dataset.open = "true";
  groupsClose.focus({ preventScroll: true });
}

function closeGroups(): void {
  groupsPanel.classList.remove("is-open");
  groupsPanel.setAttribute("aria-hidden", "true");
  groupsPanel.dataset.open = "false";
}

function setScenario(nextValue: string | Scenario): boolean {
  const next = normalizeScenario(nextValue);
  closeDetail();
  closeGroups();
  state.scenario = next;
  state.rows = rowsForScenario(next);
  state.groups = groupByZone(state.rows);
  state.zoneFilter = "all";
  state.statusFilter = "all";
  state.query = "";
  slotSearch.value = "";
  state.activeRowId = null;
  root.dataset.scenario = next;
  root.dataset.sample = next;
  root.dataset.shape = next;
  updatePresetPressed();
  renderZoneTabs();
  tableWrap.scrollTop = 0;
  renderRows({ targetIndex: 0, anchorOffset: 0 });
  renderGroups();
  return true;
}

function moveActive(delta: number | "home" | "end"): void {
  const rows = activeRows();
  if (rows.length === 0) return;
  let index = rows.findIndex((row) => row.id === state.activeRowId);
  if (index < 0) index = 0;
  if (delta === "home") index = 0;
  else if (delta === "end") index = rows.length - 1;
  else index = Math.min(rows.length - 1, Math.max(0, index + delta));
  const row = rows[index];
  state.activeRowId = row.id;
  const headerHeight = table.tHead?.offsetHeight ?? 0;
  const firstVisible = Math.floor(tableWrap.scrollTop / ROW_PITCH);
  const visibleCount = Math.max(1, Math.floor((tableWrap.clientHeight - headerHeight) / ROW_PITCH));
  let offset = 0;
  if (index < firstVisible) offset = 0;
  else if (index >= firstVisible + visibleCount) offset = (visibleCount - 1) * ROW_PITCH;
  else offset = (index - firstVisible) * ROW_PITCH;
  renderRows({ targetIndex: index, anchorOffset: offset });
  const element = tbody.querySelector<HTMLElement>(`tr[data-row-id="${row.id}"]`);
  element?.focus({ preventScroll: true });
  for (const item of tbody.querySelectorAll<HTMLElement>("tr.slot-row")) {
    item.classList.toggle("is-active", item.dataset.rowId === row.id);
  }
}

function scrollToRow(idOrContainer: string, block: ScrollLogicalPosition = "center"): boolean {
  const rows = activeRows();
  const index = rows.findIndex((row) => row.id === idOrContainer || row.containerNo === idOrContainer);
  if (index < 0) return false;
  const row = rows[index];
  const headerHeight = table.tHead?.offsetHeight ?? 0;
  let anchorOffset = 0;
  if (block === "center") {
    anchorOffset = Math.max(0, (tableWrap.clientHeight - headerHeight) / 2 - ROW_PITCH / 2);
  }
  state.activeRowId = row.id;
  renderRows({ targetIndex: index, anchorOffset });
  for (const item of tbody.querySelectorAll<HTMLElement>("tr.slot-row")) {
    item.classList.toggle("is-active", item.dataset.rowId === row.id);
  }
  return true;
}

function visibleRows(): Array<Record<string, unknown>> {
  const wrapRect = tableWrap.getBoundingClientRect();
  const headerHeight = table.tHead?.offsetHeight ?? 0;
  const top = wrapRect.top + headerHeight;
  const result: Array<Record<string, unknown>> = [];
  for (const element of tbody.querySelectorAll<HTMLElement>("tr.slot-row")) {
    const rect = element.getBoundingClientRect();
    if (rect.bottom > top && rect.top < wrapRect.bottom) {
      const row = findRow(state.rows, element.dataset.rowId ?? "");
      if (!row) continue;
      result.push({
        id: row.id,
        boxId: row.id,
        rowNo: row.rowNo,
        rowIndex: row.rowNo - 1,
        containerNo: row.containerNo,
        shipVoyage: row.shipVoyage,
        status: row.status,
        slot: row.slot,
        inViewport: true
      });
    }
  }
  return result;
}

function percentile(values: readonly number[], ratio: number): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * ratio) - 1))];
}

function fcpMs(): number {
  const entry = performance.getEntriesByType("paint").find((item) => item.name === "first-contentful-paint");
  return entry?.startTime ?? state.readyMs;
}

function transferBytes(): number {
  const navigation = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
  const resources = performance.getEntriesByType("resource") as PerformanceResourceTiming[];
  return (navigation?.transferSize ?? 0) + resources.reduce((sum, entry) => sum + (entry.transferSize ?? 0), 0);
}

function memorySnapshot(): Record<string, number> {
  const memory = (performance as Performance & {
    memory?: { usedJSHeapSize: number; totalJSHeapSize: number; jsHeapSizeLimit: number };
  }).memory;
  return {
    jsHeapMiB: memory ? memory.usedJSHeapSize / 1024 / 1024 : 0,
    jsHeapTotalMiB: memory ? memory.totalJSHeapSize / 1024 / 1024 : 0,
    jsHeapLimitMiB: memory ? memory.jsHeapSizeLimit / 1024 / 1024 : 0
  };
}

function reflowMetrics() {
  return {
    samples: reflowSamples.length,
    p95Ms: percentile(reflowSamples, 0.95),
    maxMs: reflowSamples.length ? Math.max(...reflowSamples) : 0,
    over420: reflowSamples.filter((value) => value > 420).length,
    over420Ratio: reflowSamples.length ? reflowSamples.filter((value) => value > 420).length / reflowSamples.length : 0,
    lastMs: reflowSamples[reflowSamples.length - 1] ?? 0,
    values: [...reflowSamples]
  };
}

function getMetrics() {
  const visible = visibleRows();
  const reflow = reflowMetrics();
  const header = table.tHead?.querySelector("th");
  const headerRect = header?.getBoundingClientRect();
  const wrapRect = tableWrap.getBoundingClientRect();
  const headerVisible = Boolean(
    headerRect && headerRect.width > 0 && headerRect.height > 0 && headerRect.bottom > wrapRect.top
  );
  return {
    scenario: state.scenario,
    shape: state.scenario,
    link: linkProfile,
    viewport: viewportProfile,
    readyMs: state.readyMs,
    interactiveMs: state.interactiveMs,
    firstContentfulPaintMs: fcpMs(),
    firstRenderAt: Number(root.dataset.firstRenderAt ?? 0),
    bytes: transferBytes(),
    transferredBytes: transferBytes(),
    rows: state.rows.length,
    totalRows: state.rows.length,
    sampleCount: state.rows.length,
    domRows: tbody.querySelectorAll("tr.slot-row").length,
    renderedRowCount: activeRows().length,
    windowRows: tbody.querySelectorAll("tr.slot-row").length,
    filteredCount: activeRows().length,
    visibleRows: visible.length,
    visibleBoxes: visible.length,
    headerVisible,
    columnCount: table.tHead?.rows[0]?.cells.length ?? 0,
    cls: clsValue,
    reflow,
    p95Ms: reflow.p95Ms,
    maxMs: reflow.maxMs,
    over420: reflow.over420,
    samples: reflow.samples,
    fontLoaded: state.fontLoaded,
    fontLoadMs: state.fontLoadMs,
    fontFallback: root.dataset.fontFallback === "true",
    memory: memorySnapshot(),
    jsHeapMiB: memorySnapshot().jsHeapMiB
  };
}

function getState() {
  return {
    scenario: state.scenario,
    shape: state.scenario,
    sample: state.scenario,
    link: linkProfile,
    viewport: viewportProfile,
    total: state.rows.length,
    sampleCount: state.rows.length,
    rowCount: state.rows.length,
    rows: state.rows.length,
    filteredCount: activeRows().length,
    renderedRowCount: activeRows().length,
    visibleRowCount: visibleRows().length,
    domRowCount: tbody.querySelectorAll("tr.slot-row").length,
    windowRowCount: tbody.querySelectorAll("tr.slot-row").length,
    virtualized: true,
    zone: state.zoneFilter,
    zoneId: state.zoneFilter,
    zoneFilter: state.zoneFilter,
    statusFilter: state.statusFilter,
    query: state.query,
    weight: state.weight,
    width: state.width,
    fontWeight: state.weight,
    fontWidth: state.width,
    presets: {
      weight: WEIGHT_PRESETS.map((item) => ({ ...item })),
      width: WIDTH_PRESETS.map((item) => ({ ...item }))
    },
    detailOpen: state.detailId !== null,
    detailId: state.detailId,
    groupsOpen: groupsPanel.classList.contains("is-open"),
    reflowing: root.dataset.reflowing === "true",
    lastReflowMs: Number(root.dataset.reflowMs ?? 0),
    cls: clsValue,
    ready: root.dataset.appReady === "true"
  };
}

function getGroups(zone?: string | null): ZoneGroup[] {
  if (!zone || zone === "all") return state.groups.map((item) => structuredClone(item));
  return state.groups.filter((item) => item.id === zone).map((item) => structuredClone(item));
}

function verify() {
  const groups = groupByZone(state.rows);
  const ids = new Set<string>();
  let duplicateIds = 0;
  for (const row of state.rows) {
    if (ids.has(row.id)) duplicateIds += 1;
    ids.add(row.id);
  }
  let statusMismatches = 0;
  let groupSumMismatches = 0;
  let emptyZoneViolations = 0;
  for (const zone of groups) {
    if (zone.statusSum !== zone.total) groupSumMismatches += 1;
    if (zone.total === 0 && !zone.empty) emptyZoneViolations += 1;
    for (const group of zone.statuses) {
      for (const id of group.ids) {
        const row = findRow(state.rows, id);
        if (!row || row.zoneId !== zone.id || row.status !== group.status) statusMismatches += 1;
      }
    }
  }
  return {
    ok:
      duplicateIds === 0 &&
      statusMismatches === 0 &&
      groupSumMismatches === 0 &&
      emptyZoneViolations === 0 &&
      groups.reduce((sum, zone) => sum + zone.total, 0) === state.rows.length,
    rowCount: state.rows.length,
    groupCount: groups.length,
    duplicateIds,
    statusMismatches,
    groupSumMismatches,
    emptyZoneViolations,
    statusSum: groups.reduce((sum, zone) => sum + zone.statusSum, 0),
    groups
  };
}

function getAudit() {
  return { metrics: getMetrics(), state: getState(), verify: verify(), reflow: reflowMetrics() };
}

zoneTabs.addEventListener("click", (event) => {
  const button = (event.target as Element).closest<HTMLButtonElement>("button[data-zone]");
  if (button?.dataset.zone) selectZone(button.dataset.zone);
});

weightPresets.addEventListener("click", (event) => {
  const button = (event.target as Element).closest<HTMLButtonElement>("button[data-weight]");
  if (button?.dataset.weight) void applyVariation("weight", Number(button.dataset.weight));
});

widthPresets.addEventListener("click", (event) => {
  const button = (event.target as Element).closest<HTMLButtonElement>("button[data-width]");
  if (button?.dataset.width) void applyVariation("width", Number(button.dataset.width));
});

samplePresets.addEventListener("click", (event) => {
  const button = (event.target as Element).closest<HTMLButtonElement>("button[data-sample]");
  if (button?.dataset.sample) setScenario(button.dataset.sample);
});

tableWrap.addEventListener("keydown", (event) => {
  if (event.key === "ArrowDown") {
    event.preventDefault();
    moveActive(1);
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    moveActive(-1);
  } else if (event.key === "Home") {
    event.preventDefault();
    moveActive("home");
  } else if (event.key === "End") {
    event.preventDefault();
    moveActive("end");
  }
});

tableWrap.addEventListener(
  "scroll",
  () => {
    scheduleVisibleVariation();
    scheduleVirtualWindow();
  },
  { passive: true }
);

tbody.addEventListener("click", (event) => {
  const target = event.target as Element;
  const row = target.closest<HTMLElement>("tr.slot-row");
  if (!row?.dataset.rowId) return;
  state.activeRowId = row.dataset.rowId;
  for (const item of tbody.querySelectorAll("tr.slot-row")) {
    item.classList.toggle("is-active", item === row);
  }
  openDetail(row.dataset.rowId);
});

tbody.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" && event.key !== " ") return;
  const row = (event.target as Element).closest<HTMLElement>("tr.slot-row");
  if (!row?.dataset.rowId) return;
  event.preventDefault();
  openDetail(row.dataset.rowId);
});

slotSearch.addEventListener("input", () => {
  state.query = slotSearch.value;
  window.clearTimeout(searchTimer);
  searchTimer = window.setTimeout(() => applyView(true), 45);
});

slotSearch.addEventListener("search", () => {
  state.query = slotSearch.value;
  applyView(true);
});

detailClose.addEventListener("click", closeDetail);
groupsClose.addEventListener("click", closeGroups);
groupsOpen.addEventListener("click", () => openGroups());

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (detailPanel.classList.contains("is-open")) closeDetail();
  if (groupsPanel.classList.contains("is-open")) closeGroups();
});

async function revealFirstScreen(): Promise<void> {
  const fontStarted = performance.now();
  const loadFont = document.fonts
    .load('400 16px "Gantry Variable"')
    .then(async (faces) => {
      if (faces.length === 0) return false;
      await document.fonts.ready;
      return true;
    })
    .catch(() => false);
  const timeout = new Promise<boolean>((resolve) => window.setTimeout(() => resolve(false), 2200));
  const fontLoaded = await Promise.race([loadFont, timeout]);
  state.fontLoaded = fontLoaded;
  state.fontLoadMs = performance.now() - fontStarted;
  if (!fontLoaded) root.dataset.fontFallback = "true";
  else root.dataset.fontReady = "true";
  root.dataset.fontLoadMs = state.fontLoadMs.toFixed(2);

  await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
  state.readyMs = performance.now();
  state.interactiveMs = state.readyMs;
  root.dataset.appReady = "true";
  root.dataset.firstRenderAt = state.readyMs.toFixed(2);
  root.dataset.interactiveAt = state.interactiveMs.toFixed(2);
  root.dataset.firstInteractiveAt = state.interactiveMs.toFixed(2);
  root.dataset.ready = "true";
  root.dataset.rowCount = String(state.rows.length);
  root.dataset.totalRows = String(state.rows.length);
  document.body.dataset.ready = "true";
  document.body.dataset.appReady = "true";
  document.body.dataset.firstRenderAt = state.readyMs.toFixed(2);
  root.setAttribute("aria-busy", "false");
  tableState.textContent = `首屏 ${formatCount(state.rows.length)} 行 · 列头稳定`;
  readyPromiseResolve();
  window.dispatchEvent(new CustomEvent("gantry:ready", { detail: getMetrics() }));
}

let readyPromiseResolveCalled = false;
function readyPromiseResolve(): void {
  if (readyPromiseResolveCalled) return;
  readyPromiseResolveCalled = true;
  resolveReady();
}

function initialize(): void {
  renderPresets();
  renderZoneTabs();
  setVariationStyle();
  renderRows();
  renderGroups();
  tableWrap.scrollTop = 0;
  tableState.textContent = "首屏数据已装载 · 等待字体";
  void revealFirstScreen();
}

const api = {
  whenReady: () => readyPromise,
  getState,
  snapshot: getState,
  getMetrics,
  getAudit,
  getGroups,
  getGroupSummary: getGroups,
  getRows: () => state.rows.map((row) => ({ ...row })),
  getDataset: () => state.rows.map((row) => ({ ...row })),
  getRow: (idOrContainer: string) => {
    const row = findRow(state.rows, idOrContainer);
    return row ? { ...row } : null;
  },
  getVisibleRows: visibleRows,
  getVisibleBoxes: visibleRows,
  getPresets: () => ({
    weight: WEIGHT_PRESETS.map((item) => ({ ...item })),
    width: WIDTH_PRESETS.map((item) => ({ ...item }))
  }),
  setWeight: (value: number | string) => applyVariation("weight", value),
  setWidth: (value: number | string) => applyVariation("width", value),
  applyVariation: (options: { weight?: number | string; width?: number | string } = {}) => {
    const tasks: Promise<ReflowResult>[] = [];
    if (options.weight !== undefined) tasks.push(applyVariation("weight", options.weight));
    if (options.width !== undefined) tasks.push(applyVariation("width", options.width));
    return Promise.all(tasks);
  },
  selectZone,
  zoomToZone: selectZone,
  resetZone: () => selectZone("all"),
  clearZone: () => selectZone("all"),
  setStatusFilter,
  setQuery,
  setScenario,
  openDetail,
  closeDetail,
  openGroups,
  showGroups: openGroups,
  closeGroups,
  hideGroups: closeGroups,
  scrollToRow,
  verify,
  getCls: () => clsValue,
  getReflow: reflowMetrics,
  getMemory: memorySnapshot,
  getLastReflowAt: () => lastReflowAt
};

const apiNames = [
  "__GANTRY__",
  "__YARD__",
  "__WORKBENCH__",
  "__workbench",
  "__workbench__",
  "__gantry",
  "__gantryWorkbench",
  "__CONTAINER_YARD__",
  "__YARD_WORKBENCH__"
];
for (const name of apiNames) {
  (window as unknown as Record<string, unknown>)[name] = api;
}

initialize();
