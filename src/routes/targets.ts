import { h } from "../dom";
import { mark } from "../audit-hooks";
import type { WindowRecord } from "../data/types";
import { ensureWindows, getWindows, loadFullCatalog, onWindowRecord } from "../state";

// /targets 首屏先渲染窗口馈源中携带的“当晚可排目标”行（与窗口表同一批关键数据），
// 全量目标目录资源在首屏可读之后到达并填充完整目录。
export function renderTargetsRoute(outlet: HTMLElement): () => void {
  const renderedTargetIds = new Set<string>();
  let disposed = false;

  const tbody = h("tbody", { id: "target-tbody" });
  const colgroup = h(
    "colgroup",
    null,
    h("col", { style: { width: "27%" } }),
    h("col", { style: { width: "18%" } }),
    h("col", { style: { width: "21%" } }),
    h("col", { style: { width: "15%" } }),
    h("col", { style: { width: "12%" } }),
    h("col", { style: { width: "7%" } }),
  );
  const thead = h(
    "thead",
    null,
    h("tr", null,
      h("th", { scope: "col", text: "目标名称 / 编号" }),
      h("th", { scope: "col", text: "目录标识" }),
      h("th", { scope: "col", text: "赤经 / 赤纬" }),
      h("th", { scope: "col", text: "星等 / 类型" }),
      h("th", { scope: "col", text: "星座" }),
      h("th", { scope: "col", text: "关联窗口" })),
  );
  const table = h("table", { class: "data-table", id: "target-table", "aria-label": "目标目录条目表" }, colgroup, thead, tbody);

  const searchInput = h("input", {
    class: "search-input",
    id: "target-search",
    type: "search",
    placeholder: "筛选目标名称 / 星座 / 编号",
    "aria-label": "筛选目标目录",
  }) as HTMLInputElement;
  const typeFilter = h(
    "select",
    { class: "select", id: "target-type-filter", "aria-label": "按天体类型筛选" },
    h("option", { value: "", text: "全部类型" }),
  ) as HTMLSelectElement;
  const countPill = h("strong", { id: "target-count", text: "0" });
  const note = h("div", { class: "catalog-note", id: "catalog-note", dataset: { state: "loading" } },
    h("span", { class: "note-dot", "aria-hidden": "true" }),
    h("span", { id: "catalog-note-text", text: "首屏先呈现当晚可排目标行；全量目标目录资源到达后补齐完整条目。" }));

  const toolbar = h(
    "div",
    { class: "toolbar" },
    h("label", { class: "field", for: "target-search" }, "检索", searchInput),
    h("label", { class: "field", for: "target-type-filter" }, "类型", typeFilter),
    h("span", { class: "toolbar__spacer" }),
    h("span", { class: "meta-pill" }, "已渲染目标 ", countPill),
  );

  const view = h(
    "div",
    { id: "targets-view" },
    h("div", { class: "page-head" },
      h("div", null,
        h("h1", { class: "page-head__title", text: "目标目录条目" }),
        h("p", { class: "page-head__sub", text: "当晚窗口关联的可排目标先行呈现，完整目录在后台资源到达后展开" })),
      h("div", { class: "page-head__meta" },
        h("span", { class: "meta-pill meta-pill--live", text: "路由懒加载" }))),
    h("section", { class: "card table-card" },
      toolbar,
      note,
      h("div", { class: "table-scroll table-scroll--catalog", id: "target-table-scroll" }, table)),
  );
  outlet.replaceChildren(view);
  mark("route:targets:mounted");

  function rowForTarget(target: WindowRecord["target"], windowId?: string): HTMLTableRowElement {
    return h(
      "tr",
      { dataset: { targetId: target.id } },
      h("td", { class: "target-name-cell", dataset: { field: "name" } },
        h("strong", { text: target.name }),
        h("span", { text: `${target.id} · ${target.type}` })),
      h("td", { class: "cell-id", dataset: { field: "catalog" }, text: target.designation || target.catalog }),
      h("td", { class: "cell-time", dataset: { field: "coords" } },
        h("span", { text: target.ra }),
        h("small", { text: target.dec })),
      h("td", { dataset: { field: "magtype" }, text: `${target.mag} mag · ${target.type}` }),
      h("td", { dataset: { field: "constellation" }, text: target.constellation }),
      h("td", { class: "cell-id", dataset: { field: "window" }, text: windowId ?? "—" }),
    );
  }

  function renderTonightRow(record: WindowRecord): void {
    if (renderedTargetIds.has(record.target.id)) return;
    renderedTargetIds.add(record.target.id);
    tbody.append(rowForTarget(record.target, record.id));
    updateCount();
  }

  function updateCount(): void {
    countPill.textContent = String(tbody.querySelectorAll("tr[data-target-id]").length);
  }

  function applyFilters(): void {
    const query = searchInput.value.trim().toLowerCase();
    const type = typeFilter.value;
    tbody.querySelectorAll<HTMLTableRowElement>("tr[data-target-id]").forEach((row) => {
      const text = row.textContent?.toLowerCase() ?? "";
      const typeCell = row.querySelector('[data-field="magtype"]')?.textContent ?? "";
      const matchesQuery = !query || text.includes(query);
      const matchesType = !type || typeCell.includes(type);
      row.style.display = matchesQuery && matchesType ? "" : "none";
    });
  }

  searchInput.addEventListener("input", applyFilters);
  typeFilter.addEventListener("change", applyFilters);

  const unsubscribe = onWindowRecord(renderTonightRow);
  void ensureWindows()
    .then(() => {
      if (disposed) return;
      for (const record of getWindows()) renderTonightRow(record);
      const types = new Set<string>();
      for (const record of getWindows()) types.add(record.target.type);
      loadFullCatalog()
        .then((catalog) => {
          if (disposed) return;
          for (const target of catalog.targets) types.add(target.type);
          tbody.replaceChildren();
          renderedTargetIds.clear();
          const windowByTarget = new Map<string, string>();
          for (const record of getWindows()) windowByTarget.set(record.target.id, record.id);
          for (const target of catalog.targets) {
            const row = rowForTarget(target, windowByTarget.get(target.id));
            if (!renderedTargetIds.has(target.id)) {
              renderedTargetIds.add(target.id);
              tbody.append(row);
            }
          }
          for (const type of [...types].sort()) {
            if (![...typeFilter.options].some((option) => option.value === type)) {
              typeFilter.append(h("option", { value: type, text: type }));
            }
          }
          note.dataset.state = "ready";
          note.querySelector("#catalog-note-text")?.replaceChildren(
            document.createTextNode(`全量目标目录已就绪：${catalog.count} 条；首屏当晚可排目标已全部保留。`),
          );
          updateCount();
          applyFilters();
          mark("route:targets:catalog-rendered", { count: catalog.count });
        })
        .catch(() => {
          if (disposed) return;
          note.dataset.state = "loading";
          note.querySelector("#catalog-note-text")?.replaceChildren(
            document.createTextNode("全量目录资源未到达，继续使用首屏当晚可排目标行。"),
          );
        });
    })
    .catch((error: unknown) => {
      if (disposed) return;
      tbody.append(h("tr", null, h("td", { colspan: "6", class: "detail-empty", text: `目标数据加载失败：${String(error)}` })));
    });

  return () => {
    disposed = true;
    unsubscribe();
  };
}
