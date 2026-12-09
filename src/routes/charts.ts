import { h, svg } from "../dom";
import { mark } from "../audit-hooks";
import type { WindowRecord } from "../data/types";
import { ensureWindows, onWindowRecord } from "../state";
import { statusBadge } from "../components/widgets";

const W = 960;
const H = 420;
const PAD_L = 56;
const PAD_R = 16;
const PAD_T = 18;
const PAD_B = 34;
const AXIS_START = 18 * 60;
const AXIS_END = 30 * 60;
const PLOT_W = W - PAD_L - PAD_R;
const PLOT_H = H - PAD_T - PAD_B;

function xOf(minute: number): number {
  return PAD_L + ((minute - AXIS_START) / (AXIS_END - AXIS_START)) * PLOT_W;
}

function buildGantt(records: readonly WindowRecord[]): SVGSVGElement {
  const root = svg("svg", {
    class: "gantt-svg",
    id: "charts-gantt",
    viewBox: `0 0 ${W} ${H}`,
    preserveAspectRatio: "xMidYMid meet",
    role: "img",
    "aria-label": "当晚观测窗口甘特图",
  });

  for (let hour = 18; hour <= 30; hour += 2) {
    const x = xOf(hour * 60);
    root.append(svg("line", { class: "axis-grid", x1: x, y1: PAD_T, x2: x, y2: PAD_T + PLOT_H }));
    const label = svg("text", { class: "axis-label", x: x - 16, y: H - 12 });
    label.textContent = `${String(((hour % 24) + 24) % 24).padStart(2, "0")}:00`;
    root.append(label);
  }

  const sorted = [...records].sort((a, b) => a.startMin - b.startMin);
  const laneEnds: number[] = [];
  const laneOf = new Map<string, number>();
  for (const record of sorted) {
    let lane = laneEnds.findIndex((end) => end <= record.startMin + 2);
    if (lane === -1) {
      lane = laneEnds.length;
      laneEnds.push(record.endMin);
    } else {
      laneEnds[lane] = record.endMin;
    }
    laneOf.set(record.id, lane);
  }
  const laneCount = Math.max(1, laneEnds.length);
  const laneHeight = Math.min(26, PLOT_H / laneCount);

  for (const record of sorted) {
    const lane = laneOf.get(record.id) ?? 0;
    const x = xOf(record.startMin);
    const width = Math.max(4, xOf(record.endMin) - x);
    const y = PAD_T + lane * laneHeight + 3;
    const fill = record.status === "受限" ? "#dc2626" : record.status === "窗口临近" ? "#d97706" : "#0369a1";
    const bar = svg("rect", {
      x, y, width, height: Math.max(10, laneHeight - 7), rx: 4,
      fill, opacity: 0.82,
    });
    const title = svg("title");
    title.textContent = `${record.id} ${record.startLabel}-${record.endLabel} ${record.target.name}（${record.status}）`;
    bar.append(title);
    root.append(bar);
  }

  return root;
}

export function renderChartsRoute(outlet: HTMLElement): () => void {
  const renderedIds = new Set<string>();
  let disposed = false;

  const legendBody = h("tbody", { id: "chart-legend-body" });
  const legendTable = h(
    "table",
    { class: "data-table", id: "chart-legend-table", "aria-label": "图表窗口目标对照清单" },
    h("colgroup", null,
      h("col", { style: { width: "22%" } }),
      h("col", { style: { width: "14%" } }),
      h("col", { style: { width: "40%" } }),
      h("col", { style: { width: "24%" } })),
    h("thead", null, h("tr", null,
      h("th", { scope: "col", text: "时间" }),
      h("th", { scope: "col", text: "窗口" }),
      h("th", { scope: "col", text: "目标文本" }),
      h("th", { scope: "col", text: "状态" }))),
    legendBody,
  );

  const ganttMount = h("div", { id: "charts-gantt-mount", style: { minHeight: "420px" } },
    h("div", { class: "detail-empty", text: "图表数据随窗口馈源到达后绘制…" }));

  const view = h(
    "div",
    { id: "charts-view" },
    h("div", { class: "page-head" },
      h("div", null,
        h("h1", { class: "page-head__title", text: "图表区" }),
        h("p", { class: "page-head__sub", text: "观测窗口甘特图与窗口-目标对照清单，图形由本地 SVG 即时绘制，无重型图表脚本" })),
      h("div", { class: "page-head__meta" }, h("span", { class: "meta-pill meta-pill--live", text: "本地 SVG · 零图表库" }))),
    h("div", { class: "charts-grid" },
      h("section", { class: "card gantt-card" },
        h("div", { class: "card__head" },
          h("h2", { class: "card__title", text: "夜间观测窗口甘特图" }),
          h("div", { class: "gantt-legend", "aria-label": "甘特图图例" },
            h("span", { class: "gantt-legend__item" }, h("span", { class: "gantt-legend__swatch", style: { background: "#0369a1" } }), "可排"),
            h("span", { class: "gantt-legend__item" }, h("span", { class: "gantt-legend__swatch", style: { background: "#d97706" } }), "窗口临近"),
            h("span", { class: "gantt-legend__item" }, h("span", { class: "gantt-legend__swatch", style: { background: "#dc2626" } }), "受限"))),
        h("div", { class: "card__body" }, ganttMount)),
      h("section", { class: "card table-card" },
        h("div", { class: "card__head" }, h("h2", { class: "card__title", text: "窗口与目标文本对照" })),
        h("div", { class: "legend-scroll table-scroll--legend" }, legendTable)),
    ),
  );
  outlet.replaceChildren(view);
  mark("route:charts:mounted");

  function appendLegendRow(record: WindowRecord): void {
    if (disposed || renderedIds.has(record.id)) return;
    renderedIds.add(record.id);
    legendBody.append(
      h("tr", { dataset: { chartRow: record.id } },
        h("td", { class: "cell-time", dataset: { field: "time" }, text: `${record.startLabel}–${record.endLabel}` }),
        h("td", { class: "cell-id", text: record.id }),
        h("td", { class: "cell-target", dataset: { field: "target" } },
          h("strong", { text: record.target.name }),
          h("span", { text: `${record.target.catalog} · ${record.target.constellation}` })),
        h("td", null, statusBadge(record.status)),
      ),
    );
  }

  const unsubscribe = onWindowRecord(appendLegendRow);
  void ensureWindows()
    .then((records) => {
      if (disposed) return;
      for (const record of records) appendLegendRow(record);
      ganttMount.replaceChildren(buildGantt(records));
      mark("route:charts:complete", { rows: renderedIds.size });
    })
    .catch((error: unknown) => {
      if (disposed) return;
      ganttMount.replaceChildren(h("div", { class: "detail-empty", text: `图表数据加载失败：${String(error)}` }));
    });

  return () => {
    disposed = true;
    unsubscribe();
  };
}
