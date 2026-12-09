import type { Batch } from "../types";
import { summarizeBatch } from "../data/model";
import { CHART_RENDERER_VERSION } from "../workbench/broker";

export { CHART_RENDERER_VERSION };

function escapeXml(value: string | number): string {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&apos;");
}

export function renderDispatchChartSvg(batch: Batch): string {
  const summary = summarizeBatch(batch);
  const width = 760;
  const height = 390;
  const destinationRows = summary.destinations.slice(0, 6);
  const destinationMax = Math.max(1, ...destinationRows.map((row) => row.count));
  const destinationY = 72;
  const rowHeight = 34;
  const barX = 190;
  const barMaxWidth = 360;

  const destinationBars = destinationRows
    .map((row, index) => {
      const y = destinationY + index * rowHeight;
      const barWidth = Math.round((row.count / destinationMax) * barMaxWidth);
      return `
        <text x="24" y="${y + 18}" class="chart-label">${escapeXml(row.name)}（${escapeXml(row.code)}）</text>
        <rect x="${barX}" y="${y + 4}" width="${barMaxWidth}" height="22" rx="5" fill="#e8eef7"></rect>
        <rect x="${barX}" y="${y + 4}" width="${barWidth}" height="22" rx="5" fill="#2563eb"></rect>
        <text x="${barX + barWidth + 10}" y="${y + 21}" class="chart-value">${row.count} 条</text>`;
    })
    .join("");

  const dockY = 286;
  const dockRows = batch.dockStatus.slice(0, 6);
  const dockBars = dockRows
    .map((zone, index) => {
      const y = dockY + index * 18;
      const ratio = zone.capacity > 0 ? zone.occupancy / zone.capacity : 0;
      const barWidth = Math.round(150 * ratio);
      const color = zone.status === "maintenance" ? "#b45309" : zone.status === "occupied" ? "#dc2626" : "#16a34a";
      return `
        <text x="24" y="${y + 12}" class="chart-small">${escapeXml(zone.zoneName)}</text>
        <rect x="170" y="${y + 2}" width="150" height="11" rx="4" fill="#e8eef7"></rect>
        <rect x="170" y="${y + 2}" width="${barWidth}" height="11" rx="4" fill="${color}"></rect>
        <text x="330" y="${y + 12}" class="chart-small">${zone.occupancy}/${zone.capacity}</text>`;
    })
    .join("");

  return `
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeXml(batch.code)} 条目与装卸区图表" data-chart-version="${CHART_RENDERER_VERSION}">
      <style>
        .chart-title { font: 700 20px "Noto Sans CJK SC", "Microsoft YaHei", system-ui, sans-serif; fill: #10233f; }
        .chart-section { font: 700 14px "Noto Sans CJK SC", "Microsoft YaHei", system-ui, sans-serif; fill: #334155; }
        .chart-label { font: 500 13px "Noto Sans CJK SC", "Microsoft YaHei", system-ui, sans-serif; fill: #1f2937; }
        .chart-value { font: 700 13px "Noto Sans CJK SC", "Microsoft YaHei", system-ui, sans-serif; fill: #1d4ed8; }
        .chart-small { font: 500 11px "Noto Sans CJK SC", "Microsoft YaHei", system-ui, sans-serif; fill: #334155; }
      </style>
      <text x="24" y="34" class="chart-title">${escapeXml(batch.code)} · 目的地条目分布与月台占用</text>
      <text x="24" y="58" class="chart-section">包裹条目摘要：${batch.items.length} 条引用 / ${summarizeBatch(batch).uniquePackages} 个唯一包裹</text>
      ${destinationBars}
      <text x="24" y="270" class="chart-section">装卸区状态（图表资源在跨标签 Broker 中仅加载一次）</text>
      ${dockBars}
    </svg>`;
}
