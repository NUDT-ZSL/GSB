import { h } from "../dom";
import { mark } from "../audit-hooks";
import type { WindowRecord } from "../data/types";
import { ensureWindows, getWindows, onWindowRecord, runtimeConfig, selectionStore } from "../state";
import { constraintTags, detailGrid, statusBadge, targetCell, timeCell } from "../components/widgets";
import { createMiniTimeline, updateMiniTimelineSelection } from "../components/mini-timeline";

const DATASET_ROW_TOTAL: Record<string, number> = { baseline: 24, scale3: 72 };

export function renderWindowsRoute(outlet: HTMLElement): () => void {
  const renderedIds = new Set<string>();
  let disposed = false;
  let selectedId: string | null = null;
  let timelineSvg: SVGSVGElement | null = null;

  const totalRows = DATASET_ROW_TOTAL[runtimeConfig().dataset] ?? 24;

  // ---- 表格（固定列宽 + 固定高度滚动区，行增量追加不推移表外节点） ----
  const tbody = h("tbody", { id: "window-tbody" });
  const colgroup = h(
    "colgroup",
    null,
    h("col", { class: "col-w-time" }),
    h("col", { class: "col-w-id" }),
    h("col", { class: "col-w-target" }),
    h("col", { class: "col-w-instrument" }),
    h("col", { class: "col-w-cons" }),
    h("col", { class: "col-w-status" }),
  );
  const thead = h(
    "thead",
    null,
    h(
      "tr",
      null,
      h("th", { scope: "col", text: "观测时间" }),
      h("th", { scope: "col", text: "窗口号" }),
      h("th", { scope: "col", text: "可排目标" }),
      h("th", { scope: "col", text: "仪器 / 台站" }),
      h("th", { scope: "col", text: "观测窗口约束" }),
      h("th", { scope: "col", text: "状态" }),
    ),
  );
  const table = h(
    "table",
    { class: "data-table", id: "window-table", "aria-label": "当晚观测窗口表" },
    colgroup,
    thead,
    tbody,
  );

  const meterFill = h("span", { class: "feed-meter__fill" });
  const meterLabel = h("span", { id: "feed-meter-label", text: `接收 0/${totalRows} 行` });
  const metaCount = h("strong", { id: "meta-window-count", text: "0" });

  const tableCard = h(
    "section",
    { class: "card table-card", "aria-label": "观测窗口表" },
    h(
      "div",
      { class: "card__head" },
      h("h2", { class: "card__title", id: "window-table-title", text: "当晚观测窗口表" }),
      h(
        "div",
        { class: "feed-meter", "aria-live": "off" },
        h("span", { class: "feed-meter__track" }, meterFill),
        meterLabel,
      ),
    ),
    h("div", { class: "table-scroll table-scroll--windows", id: "window-table-scroll" }, table),
  );

  // ---- 首屏图表交互控件（与正文同一次渲染绑定，点击即时高亮） ----
  const chipStrip = h("div", {
    class: "chip-strip",
    id: "window-chip-strip",
    role: "group",
    "aria-label": "观测窗口快捷选择控件",
  });
  const windowSelect = h(
    "select",
    { class: "select", id: "window-select", "aria-label": "选择观测窗口" },
    h("option", { value: "", text: "选择观测窗口…" }),
  );
  const readout = h("span", { class: "control-readout", id: "window-readout" });
  readout.innerHTML = "当前：<strong>未选择</strong>";

  const prevBtn = h("button", { class: "btn", id: "prev-window-btn", type: "button", text: "◀ 上一窗口" });
  const nextBtn = h("button", { class: "btn btn--primary", id: "next-window-btn", type: "button", text: "下一窗口 ▶" });

  const controlCard = h(
    "section",
    { class: "card control-card", "aria-label": "首屏图表交互控件" },
    h(
      "div",
      { class: "card__body" },
      h(
        "div",
        { class: "control-bar" },
        h("label", { class: "field", for: "window-select", text: "窗口控件" }, windowSelect),
        prevBtn,
        nextBtn,
        h("span", { class: "control-bar__spacer" }),
        readout,
      ),
      chipStrip,
    ),
  );

  // ---- 右侧：关键轻量时间轴 + 高亮明细 + 延迟加载的图表区 ----
  const timelineMount = h("div", { id: "mini-timeline-mount" });
  timelineSvg = createMiniTimeline([], null);
  timelineMount.append(timelineSvg);

  const detailMount = h("div", { id: "selection-detail" }, detailGrid(null));
  const fullChartMount = h(
    "div",
    {
      class: "chart-mount chart-mount--full",
      "data-full-chart-mount": "windows",
      "aria-label": "延迟加载的多轨图表区",
    },
    h("div", {
      class: "chart-placeholder",
      style: { display: "flex", alignItems: "center", justifyContent: "center", color: "var(--ink-400)", fontSize: "12px", textAlign: "center", padding: "0 12px" },
      text: "图表区脚本在首屏可读正文之后加载",
    }),
  );

  const sideStack = h(
    "div",
    { class: "side-stack" },
    h(
      "section",
      { class: "card" },
      h("div", { class: "card__head" }, h("h2", { class: "card__title", text: "窗口时间轴" })),
      h("div", { class: "card__body", style: { padding: "8px 12px 12px" } }, timelineMount),
    ),
    h(
      "section",
      { class: "card" },
      h("div", { class: "card__head" }, h("h2", { class: "card__title", text: "所选窗口高亮反馈" })),
      h("div", { class: "card__body" }, detailMount),
    ),
    h(
      "section",
      { class: "card" },
      h("div", { class: "card__head" }, h("h2", { class: "card__title", text: "图表区 · 多轨甘特" })),
      fullChartMount,
    ),
  );

  const view = h(
    "div",
    { id: "window-view" },
    h(
      "div",
      { class: "page-head" },
      h(
        "div",
        null,
        h("h1", { class: "page-head__title", text: "观测窗口表" }),
        h("p", { class: "page-head__sub", text: "凤凰岭台站 · 2026-12-10 夜间 · 按开始时间排序的可排目标行与观测窗口约束" }),
      ),
      h(
        "div",
        { class: "page-head__meta" },
        h("span", { class: "meta-pill" }, "窗口行 ", metaCount),
        h("span", { class: "meta-pill meta-pill--live", text: "低带宽首屏" }),
      ),
    ),
    controlCard,
    h("div", { class: "windows-grid" }, tableCard, sideStack),
  );
  outlet.replaceChildren(view);
  mark("route:windows:mounted");

  // ---- 选中反馈：行高亮 + 控件态 + 时间轴标记 + 明细卡（纯样式/属性，无布局变化） ----
  function syncSelection(id: string, source: string): void {
    selectedId = id;
    selectionStore.select(id, source);
    tbody.querySelectorAll("tr[data-window-id]").forEach((row) => {
      const active = row.getAttribute("data-window-id") === id;
      row.classList.toggle("is-selected", active);
      row.setAttribute("aria-selected", active ? "true" : "false");
    });
    chipStrip.querySelectorAll<HTMLElement>("[data-window-chip]").forEach((chip) => {
      chip.classList.toggle("is-active", chip.getAttribute("data-window-chip") === id);
      chip.setAttribute("aria-pressed", chip.getAttribute("data-window-chip") === id ? "true" : "false");
    });
    if (windowSelect.value !== id) windowSelect.value = id;
    const record = getWindows().find((item) => item.id === id) ?? null;
    detailMount.replaceChildren(detailGrid(record));
    if (timelineSvg) updateMiniTimelineSelection(timelineSvg, getWindows(), id);
    readout.innerHTML = record
      ? `当前：<strong>${id}</strong> · ${record.startLabel}–${record.endLabel} ${record.target.name}`
      : `当前：<strong>${id}</strong>`;
  }

  function refreshTimeline(): void {
    timelineSvg = createMiniTimeline(getWindows(), selectedId);
    timelineMount.replaceChildren(timelineSvg);
  }

  function updateMeter(): void {
    const count = renderedIds.size;
    meterFill.style.width = `${Math.min(100, (count / totalRows) * 100)}%`;
    meterLabel.textContent = `接收 ${count}/${totalRows} 行`;
    metaCount.textContent = String(count);
  }

  function appendRecord(record: WindowRecord): void {
    if (disposed || renderedIds.has(record.id)) return;
    renderedIds.add(record.id);

    const row = h(
      "tr",
      { dataset: { windowId: record.id, index: String(record.index) }, "aria-selected": "false" },
      timeCell(record),
      h("td", { class: "cell-id", dataset: { field: "id" }, text: record.id }),
      targetCell(record),
      h("td", { class: "cell-instrument", dataset: { field: "instrument" }, text: record.instrument }),
      h("td", { dataset: { field: "constraints" } }, constraintTags(record.constraints)),
      h("td", { dataset: { field: "status" } }, statusBadge(record.status)),
    );
    tbody.append(row);

    chipStrip.append(
      h("button", {
        type: "button",
        class: "chip",
        dataset: { windowChip: record.id },
        title: `${record.id} ${record.startLabel} ${record.target.name}`,
        "aria-pressed": "false",
        text: `${record.startLabel} ${record.target.name}`,
      }),
    );
    windowSelect.append(h("option", { value: record.id, text: `${record.id} ${record.startLabel} ${record.target.name}` }));
    updateMeter();

    if (selectedId === null) {
      syncSelection(record.id, "auto-first-record");
    } else {
      refreshTimeline();
    }
  }

  function stepSelection(delta: number): void {
    const ids = getWindows().map((record) => record.id);
    if (ids.length === 0) return;
    const current = selectedId && ids.includes(selectedId) ? ids.indexOf(selectedId) : 0;
    const next = (current + delta + ids.length) % ids.length;
    syncSelection(ids[next], delta > 0 ? "next-button" : "prev-button");
  }

  chipStrip.addEventListener("click", (event) => {
    const chip = (event.target as Element).closest<HTMLElement>("[data-window-chip]");
    if (chip?.dataset.windowChip) syncSelection(chip.dataset.windowChip, "chip-click");
  });
  tbody.addEventListener("click", (event) => {
    const row = (event.target as Element).closest<HTMLTableRowElement>("tr[data-window-id]");
    const id = row?.dataset.windowId;
    if (id) syncSelection(id, "row-click");
  });
  windowSelect.addEventListener("change", () => {
    if (windowSelect.value) syncSelection(windowSelect.value, "select-change");
  });
  nextBtn.addEventListener("click", () => stepSelection(1));
  prevBtn.addEventListener("click", () => stepSelection(-1));

  const unsubscribeRecords = onWindowRecord(appendRecord);
  void ensureWindows()
    .then(() => {
      if (disposed) return;
      for (const record of getWindows()) appendRecord(record);
      refreshTimeline();
      mark("route:windows:rows-complete", { rows: renderedIds.size });
    })
    .catch((error: unknown) => {
      if (disposed) return;
      tbody.append(
        h("tr", null, h("td", { colspan: "6", class: "detail-empty", text: `窗口数据加载失败：${String(error)}` })),
      );
    });

  return () => {
    disposed = true;
    unsubscribeRecords();
  };
}
