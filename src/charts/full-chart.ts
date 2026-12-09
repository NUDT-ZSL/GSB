import { svg } from "../dom";
import { mark } from "../audit-hooks";
import type { WindowRecord } from "../data/types";
import { ensureWindows } from "../state";

// 图表区增强脚本：只在首屏可读正文出现后由 state.scheduleLateEnhancements() 动态导入。
// 自包含多轨甘特，不依赖任何第三方图表库；挂载点在首屏已预留固定高度，因此到达不产生位移。
const W = 700;
const H = 300;
const PAD_L = 46;
const PAD_R = 12;
const PAD_T = 14;
const PAD_B = 26;
const AXIS_START = 18 * 60;
const AXIS_END = 30 * 60;
const PLOT_W = W - PAD_L - PAD_R;
const PLOT_H = H - PAD_T - PAD_B;

function xOf(minute: number): number {
  return PAD_L + ((minute - AXIS_START) / (AXIS_END - AXIS_START)) * PLOT_W;
}

function renderFullGantt(records: readonly WindowRecord[]): SVGSVGElement {
  const root = svg("svg", {
    style: "width:100%;height:100%;display:block",
    viewBox: `0 0 ${W} ${H}`,
    preserveAspectRatio: "xMidYMid meet",
    role: "img",
    "aria-label": "延迟加载的图表区多轨甘特",
  });

  for (let hour = 18; hour <= 30; hour += 2) {
    const x = xOf(hour * 60);
    root.append(svg("line", { class: "axis-grid", x1: x, y1: PAD_T, x2: x, y2: PAD_T + PLOT_H }));
    const label = svg("text", { class: "axis-label", x: x - 14, y: H - 8 });
    label.textContent = `${String(((hour % 24) + 24) % 24).padStart(2, "0")}`;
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
  const laneHeight = Math.min(18, PLOT_H / laneCount);

  for (const record of sorted) {
    const lane = laneOf.get(record.id) ?? 0;
    const x = xOf(record.startMin);
    const width = Math.max(3, xOf(record.endMin) - x);
    const y = PAD_T + lane * laneHeight + 2;
    const color = record.status === "受限" ? "#b91c1c" : record.status === "窗口临近" ? "#b45309" : "#1d3f6e";
    const bar = svg("rect", {
      x, y, width, height: Math.max(8, laneHeight - 5), rx: 3, fill: color, opacity: 0.85,
    });
    const title = svg("title");
    title.textContent = `${record.id} ${record.startLabel}-${record.endLabel} ${record.target.name}`;
    bar.append(title);
    root.append(bar);
  }
  return root;
}

export function mountFullCharts(root: ParentNode = document): void {
  const mounts = root.querySelectorAll<HTMLElement>("[data-full-chart-mount]");
  if (mounts.length === 0) {
    mark("late:chart-no-mount");
    return;
  }
  void ensureWindows().then((records) => {
    for (const mount of Array.from(mounts)) {
      mount.replaceChildren(renderFullGantt(records));
    }
    mark("late:chart-mounted", { mounts: mounts.length, records: records.length });
  });
}
