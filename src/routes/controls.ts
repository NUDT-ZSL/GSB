import { h } from "../dom";
import { mark } from "../audit-hooks";
import type { WindowRecord, WindowStatus } from "../data/types";
import { ensureWindows, getWindows, onWindowRecord, selectionStore } from "../state";
import { constraintTags, detailGrid, statusBadge, targetCell, timeCell } from "../components/widgets";

const STATUSES: WindowStatus[] = ["可排", "窗口临近", "受限"];

export function renderControlsRoute(outlet: HTMLElement): () => void {
  const renderedIds = new Set<string>();
  let disposed = false;
  let selectedId: string | null = null;

  const listBody = h("tbody", { id: "control-window-body" });
  const colgroup = h(
    "colgroup",
    null,
    h("col", { style: { width: "16%" } }),
    h("col", { style: { width: "12%" } }),
    h("col", { style: { width: "30%" } }),
    h("col", { style: { width: "30%" } }),
    h("col", { style: { width: "12%" } }),
  );
  const listTable = h(
    "table",
    { class: "data-table", id: "control-window-table", "aria-label": "控件台窗口列表" },
    colgroup,
    h("thead", null, h("tr", null,
      h("th", { scope: "col", text: "时间" }),
      h("th", { scope: "col", text: "窗口号" }),
      h("th", { scope: "col", text: "目标" }),
      h("th", { scope: "col", text: "约束" }),
      h("th", { scope: "col", text: "状态" }))),
    listBody,
  );

  const windowSelect = h(
    "select",
    { class: "select", id: "controls-window-select", "aria-label": "控件台选择观测窗口" },
    h("option", { value: "", text: "选择观测窗口…" }),
  ) as HTMLSelectElement;
  const prevBtn = h("button", { class: "btn", id: "controls-prev-btn", type: "button", text: "◀ 上一个" });
  const nextBtn = h("button", { class: "btn btn--accent", id: "controls-next-btn", type: "button", text: "下一个窗口 ▶" });
  const locateBtn = h("button", { class: "btn btn--primary", id: "controls-locate-btn", type: "button", text: "高亮当前窗口" });

  const statusChecks = new Map<WindowStatus, HTMLInputElement>();
  const checkGroup = h("div", { class: "check-group", role: "group", "aria-label": "按状态过滤窗口" });
  for (const status of STATUSES) {
    const input = h("input", { type: "checkbox", id: `status-filter-${status}`, checked: true }) as HTMLInputElement;
    statusChecks.set(status, input);
    checkGroup.append(h("label", { class: "check-item", for: `status-filter-${status}` }, input, ` ${status}`));
  }

  const detailMount = h("div", { id: "controls-detail", "aria-live": "polite" }, detailGrid(null));

  const panel = h(
    "section",
    { class: "card", id: "control-panel", "aria-label": "交互控件面板" },
    h("div", { class: "card__head" }, h("h2", { class: "card__title", text: "观测窗口交互控件" })),
    h("div", { class: "card__body" },
      h("div", { class: "control-panel__row" },
        h("label", { class: "field", for: "controls-window-select", text: "窗口" }, windowSelect),
        prevBtn,
        nextBtn,
        locateBtn),
      h("div", { class: "control-panel__row" },
        h("span", { class: "field", text: "状态过滤" }),
        checkGroup),
      h("div", { class: "control-panel__row" },
        h("span", { class: "control-readout", id: "controls-readout", text: "尚未选择窗口" }))),
  );

  const listCard = h(
    "section",
    { class: "card table-card" },
    h("div", { class: "card__head" }, h("h2", { class: "card__title", text: "可操作窗口列表（点击行亦可选中）" })),
    h("div", { class: "table-scroll table-scroll--control-list" }, listTable),
  );

  const detailCard = h(
    "section",
    { class: "card" },
    h("div", { class: "card__head" }, h("h2", { class: "card__title", text: "选择反馈与约束明细" })),
    h("div", { class: "card__body" }, detailMount),
  );

  const view = h(
    "div",
    { id: "controls-view" },
    h("div", { class: "page-head" },
      h("div", null,
        h("h1", { class: "page-head__title", text: "交互控件台" }),
        h("p", { class: "page-head__sub", text: "窗口选择、状态过滤与高亮反馈的完整控件路由；所有反馈均在本地即时完成" })),
      h("div", { class: "page-head__meta" }, h("span", { class: "meta-pill meta-pill--live", text: "事件响应 < 400ms 目标" }))),
    h("div", { class: "controls-grid" }, listCard, h("div", { class: "side-stack" }, panel, detailCard)),
  );
  outlet.replaceChildren(view);
  mark("route:controls:mounted");

  function applyStatusFilter(): void {
    const active = new Set<WindowStatus>(
      [...statusChecks.entries()].filter(([, input]) => input.checked).map(([status]) => status),
    );
    listBody.querySelectorAll<HTMLTableRowElement>("tr[data-window-id]").forEach((row) => {
      const status = row.dataset.status as WindowStatus | undefined;
      row.style.display = status && active.has(status) ? "" : "none";
    });
  }
  statusChecks.forEach((input) => input.addEventListener("change", applyStatusFilter));

  function syncSelection(id: string, source: string): void {
    selectedId = id;
    selectionStore.select(id, source);
    listBody.querySelectorAll<HTMLTableRowElement>("tr[data-window-id]").forEach((row) => {
      const active = row.dataset.windowId === id;
      row.classList.toggle("is-selected", active);
      row.setAttribute("aria-selected", active ? "true" : "false");
    });
    if (windowSelect.value !== id) windowSelect.value = id;
    const record = getWindows().find((item) => item.id === id) ?? null;
    detailMount.dataset.selectedId = id;
    detailMount.replaceChildren(detailGrid(record));
    const readout = document.getElementById("controls-readout");
    if (readout && record) readout.textContent = `当前选中 ${record.id} · ${record.startLabel}–${record.endLabel} · ${record.target.name}`;
  }

  function step(delta: number): void {
    const ids = getWindows().map((record) => record.id);
    if (ids.length === 0) return;
    const current = selectedId && ids.includes(selectedId) ? ids.indexOf(selectedId) : 0;
    syncSelection(ids[(current + delta + ids.length) % ids.length], delta > 0 ? "controls-next" : "controls-prev");
  }

  nextBtn.addEventListener("click", () => step(1));
  prevBtn.addEventListener("click", () => step(-1));
  locateBtn.addEventListener("click", () => {
    if (selectedId) syncSelection(selectedId, "locate-button");
  });
  windowSelect.addEventListener("change", () => {
    if (windowSelect.value) syncSelection(windowSelect.value, "controls-select");
  });
  listBody.addEventListener("click", (event) => {
    const row = (event.target as Element).closest<HTMLTableRowElement>("tr[data-window-id]");
    const id = row?.dataset.windowId;
    if (id) syncSelection(id, "controls-row-click");
  });

  function appendRecord(record: WindowRecord): void {
    if (disposed || renderedIds.has(record.id)) return;
    renderedIds.add(record.id);
    listBody.append(
      h("tr", { dataset: { windowId: record.id, status: record.status }, "aria-selected": "false" },
        timeCell(record),
        h("td", { class: "cell-id", text: record.id }),
        targetCell(record),
        h("td", { dataset: { field: "constraints" } }, constraintTags(record.constraints)),
        h("td", null, statusBadge(record.status))),
    );
    windowSelect.append(h("option", { value: record.id, text: `${record.id} ${record.startLabel} ${record.target.name}` }));
    if (selectedId === null) syncSelection(record.id, "auto-first-record");
    applyStatusFilter();
  }

  const unsubscribe = onWindowRecord(appendRecord);
  void ensureWindows()
    .then(() => {
      if (disposed) return;
      for (const record of getWindows()) appendRecord(record);
      applyStatusFilter();
      mark("route:controls:rows-complete", { rows: renderedIds.size });
    })
    .catch((error: unknown) => {
      if (disposed) return;
      listBody.append(h("tr", null, h("td", { colspan: "5", class: "detail-empty", text: `窗口数据加载失败：${String(error)}` })));
    });

  return () => {
    disposed = true;
    unsubscribe();
  };
}
