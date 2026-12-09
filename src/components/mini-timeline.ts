import { svg } from "../dom";
import type { WindowRecord } from "../data/types";

// 首屏关键轻量时间轴：零依赖 SVG，随窗口记录增量绘制；
// 选中反馈只改 fill / transform / data-active，不产生布局位移。
const VIEW_W = 340;
const VIEW_H = 236;
const PAD_L = 38;
const PAD_R = 12;
const PAD_T = 16;
const PAD_B = 28;
const AXIS_START = 18 * 60; // 18:00
const AXIS_END = 30 * 60; // 次日 06:00
const PLOT_W = VIEW_W - PAD_L - PAD_R;
const PLOT_H = VIEW_H - PAD_T - PAD_B;

function xOf(minute: number): number {
  return PAD_L + ((minute - AXIS_START) / (AXIS_END - AXIS_START)) * PLOT_W;
}

interface Track {
  end: number;
}

function assignTracks(records: readonly WindowRecord[]): Map<string, number> {
  const sorted = [...records].sort((a, b) => a.startMin - b.startMin || a.endMin - b.endMin);
  const tracks: Track[] = [];
  const result = new Map<string, number>();
  for (const record of sorted) {
    let trackIndex = tracks.findIndex((track) => track.end <= record.startMin + 2);
    if (trackIndex === -1) {
      trackIndex = tracks.length;
      tracks.push({ end: record.endMin });
    } else {
      tracks[trackIndex].end = record.endMin;
    }
    result.set(record.id, trackIndex);
  }
  return result;
}

export function createMiniTimeline(records: readonly WindowRecord[], selectedId: string | null): SVGSVGElement {
  const root = svg("svg", {
    class: "chart-mount",
    viewBox: `0 0 ${VIEW_W} ${VIEW_H}`,
    role: "img",
    "aria-label": "当晚观测窗口时间轴，橙色标记为当前所选窗口",
  });

  // 网格与时间刻度（每两小时）
  for (let hour = 18; hour <= 30; hour += 2) {
    const minute = hour * 60;
    const x = xOf(minute);
    root.append(svg("line", { class: "axis-grid", x1: x, y1: PAD_T, x2: x, y2: PAD_T + PLOT_H }));
    const labelMinute = ((hour % 24) + 24) % 24;
    const label = svg("text", { class: "axis-label", x: x - 12, y: VIEW_H - 10 });
    label.textContent = `${String(labelMinute).padStart(2, "0")}:00`;
    root.append(label);
  }

  const trackMap = assignTracks(records);
  const trackCount = Math.max(1, ...trackMap.values()) + 1;
  const trackHeight = Math.min(15, PLOT_H / trackCount);
  const barHeight = Math.max(7, trackHeight - 4);

  for (const record of records) {
    const track = trackMap.get(record.id) ?? 0;
    const x = xOf(record.startMin);
    const width = Math.max(3, xOf(record.endMin) - x);
    const y = PAD_T + track * trackHeight + (trackHeight - barHeight) / 2;
    const bar = svg("rect", {
      class: `window-bar${record.id === selectedId ? " is-active" : ""}`,
      x,
      y,
      width,
      height: barHeight,
      rx: 3,
      "data-window-bar": record.id,
    });
    const title = svg("title");
    title.textContent = `${record.id} ${record.startLabel}–${record.endLabel} ${record.target.name}`;
    bar.append(title);
    root.append(bar);
  }

  // 选中标记线（transform 移动，不触发布局位移）
  const markerGroup = svg("g", { id: "mini-marker", "data-active": selectedId ? "true" : "false" });
  const selected = records.find((record) => record.id === selectedId);
  const markerX = selected ? xOf((selected.startMin + selected.endMin) / 2) : PAD_L;
  markerGroup.setAttribute("transform", `translate(${markerX},0)`);
  markerGroup.append(
    svg("line", { class: "mini-marker-line", x1: 0, y1: PAD_T - 4, x2: 0, y2: PAD_T + PLOT_H + 4 }),
    svg("circle", { cx: 0, cy: PAD_T - 6, r: 4, fill: "#c2410c", stroke: "#fff", "stroke-width": 1.5 }),
  );
  root.append(markerGroup);

  return root;
}

export function updateMiniTimelineSelection(svgRoot: SVGSVGElement, records: readonly WindowRecord[], selectedId: string | null): void {
  svgRoot.querySelectorAll<SVGRectElement>("[data-window-bar]").forEach((bar) => {
    bar.classList.toggle("is-active", bar.getAttribute("data-window-bar") === selectedId);
  });
  const marker = svgRoot.querySelector<SVGGElement>("#mini-marker");
  if (marker) {
    const selected = records.find((record) => record.id === selectedId);
    marker.setAttribute("data-active", selected ? "true" : "false");
    const markerX = selected ? xOf((selected.startMin + selected.endMin) / 2) : PAD_L;
    marker.setAttribute("transform", `translate(${markerX},0)`);
  }
}
