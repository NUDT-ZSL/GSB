import type { LedgerEntry, LedgerState } from "../core/ledger.ts";
import {
  REVIEW_STATUS_LABELS as STATUS_LABELS,
  REVIEW_STATUSES as ALL_STATUSES,
  type ReviewStatus,
  type RoastBatch,
} from "../core/types.ts";
import { escapeHtml } from "./dom.ts";

function detailCurveSvg(batch: RoastBatch): string {
  const width = 420;
  const height = 150;
  const paddingX = 34;
  const paddingY = 18;
  const temperatures = batch.curveTemperatures;
  const minimum = Math.floor(Math.min(...temperatures) / 10) * 10;
  const maximum = Math.ceil(Math.max(...temperatures) / 10) * 10;
  const span = Math.max(1, maximum - minimum);
  const lastMinute = Math.max(1, temperatures.length - 1);
  const xFor = (minute: number): number => paddingX + (minute / lastMinute) * (width - paddingX * 2);
  const yFor = (temperature: number): number =>
    height - paddingY - ((temperature - minimum) / span) * (height - paddingY * 2);
  const points = temperatures.map((temperature, minute) => `${xFor(minute).toFixed(1)},${yFor(temperature).toFixed(1)}`).join(" ");
  const gridLines = [0, 0.5, 1]
    .map((ratio) => {
      const y = paddingY + ratio * (height - paddingY * 2);
      const value = Math.round(maximum - ratio * span);
      return `<line x1="${paddingX}" y1="${y.toFixed(1)}" x2="${width - paddingX}" y2="${y.toFixed(1)}" class="chart-grid"></line><text x="6" y="${(y + 4).toFixed(1)}" class="chart-axis">${value}</text>`;
    })
    .join("");
  const crackTemperature = temperatures[batch.crackMinute] ?? batch.crackTemperatureC;
  const crackMarker = `<circle cx="${xFor(batch.crackMinute).toFixed(1)}" cy="${yFor(crackTemperature).toFixed(
    1,
  )}" r="4" class="chart-crack"></circle><text x="${(xFor(batch.crackMinute) + 7).toFixed(1)}" y="${(
    yFor(crackTemperature) - 7
  ).toFixed(1)}" class="chart-label">一爆 ${batch.crackTemperatureC.toFixed(1)}℃</text>`;
  const minuteLabels = batch.curveTemperatures
    .map((_, minute) => minute)
    .filter((minute) => minute % 2 === 0 || minute === lastMinute)
    .map((minute) => `<text x="${xFor(minute).toFixed(1)}" y="${height - 4}" class="chart-axis chart-x">${minute}′</text>`)
    .join("");
  return `<svg class="detail-curve" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeHtml(batch.curveSummary)}">${gridLines}<polyline points="${points}" fill="none" class="chart-line" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"></polyline>${crackMarker}${minuteLabels}</svg>`;
}

function minuteTable(batch: RoastBatch): string {
  return `<div class="minute-table-wrap"><table class="minute-table"><thead><tr><th scope="col">分钟</th><th scope="col">豆温℃</th><th scope="col">升温℃/min</th></tr></thead><tbody>${batch.curveTemperatures
    .map((temperature, minute) => {
      const previous = batch.curveTemperatures[minute - 1] ?? temperature;
      const rate = minute === 0 ? 0 : Math.max(0, temperature - previous);
      return `<tr><td>${minute}</td><td>${temperature.toFixed(1)}</td><td>${rate.toFixed(1)}</td></tr>`;
    })
    .join("")}</tbody></table></div>`;
}

export function detailHtml(batch: RoastBatch, viewIndex: number, status: ReviewStatus, reviewNote: string): string {
  const statusButtons = ALL_STATUSES.map((value) => {
    const label = STATUS_LABELS[value];
    return `<button type="button" class="status-choice ${status === value ? "is-selected" : ""}" data-review-status="${value}" aria-pressed="${status === value}">${label}</button>`;
  }).join("");
  const flavorTags = batch.flavorNotes.map((note) => `<li>${escapeHtml(note)}</li>`).join("");
  return `
    <div class="detail-hero">
      <p class="detail-eyebrow">第 ${viewIndex + 1} 行 · ${escapeHtml(batch.date)} · ${escapeHtml(batch.shift)}</p>
      <h3 id="detail-title-text">${escapeHtml(batch.id)}</h3>
      <p class="detail-bean">${escapeHtml(batch.beanName)} <span class="process-tag">${escapeHtml(batch.process)}</span></p>
      <div class="detail-score-row">
        <span class="score-ring" aria-label="风味评分 ${batch.flavorScore.toFixed(1)} 分">${batch.flavorScore.toFixed(1)}</span>
        <ul class="flavor-tags">${flavorTags}</ul>
      </div>
    </div>
    <section class="detail-section">
      <h4>核对结论</h4>
      <div class="status-choice-group" role="group" aria-label="批次核对状态">${statusButtons}</div>
      <label class="note-label" for="review-note-input">当班核对备注</label>
      <textarea id="review-note-input" class="review-note-input" rows="3" maxlength="1000" placeholder="记录复测、异常或交接说明（可选）">${escapeHtml(reviewNote)}</textarea>
      <div class="detail-actions">
        <button type="button" class="button primary" id="save-and-next">记录并核对下一行</button>
        <button type="button" class="button secondary" id="detail-close-inline">关闭侧栏</button>
      </div>
      <p class="handoff-line" id="detail-handoff">交接起始行：第 ${viewIndex + 1} 行（${escapeHtml(batch.id)}）</p>
    </section>
    <section class="detail-section">
      <h4>烘焙参数</h4>
      <dl class="detail-metrics">
        <div><dt>产地</dt><dd>${escapeHtml(batch.origin)}</dd></div>
        <div><dt>烘焙师</dt><dd>${escapeHtml(batch.operator)}</dd></div>
        <div><dt>投豆量</dt><dd>${batch.greenWeightKg.toFixed(1)} kg</dd></div>
        <div><dt>出炉豆重</dt><dd>${batch.roastedWeightKg.toFixed(2)} kg</dd></div>
        <div><dt>脱水率</dt><dd>${batch.dehydrationRatePct.toFixed(1)}%</dd></div>
        <div><dt>一爆</dt><dd>第 ${batch.crackMinute} 分钟 / ${batch.crackTemperatureC.toFixed(1)}℃</dd></div>
        <div><dt>发展时间</dt><dd>${batch.developmentSeconds} 秒</dd></div>
        <div><dt>峰值升温</dt><dd>${batch.peakRiseCpm.toFixed(1)} ℃/min</dd></div>
      </dl>
    </section>
    <section class="detail-section">
      <h4>逐分钟温度曲线摘要</h4>
      <p class="curve-summary-text">${escapeHtml(batch.curveSummary)}</p>
      ${detailCurveSvg(batch)}
      <details class="minute-details"><summary>查看逐分钟读数（${batch.curveTemperatures.length} 点）</summary>${minuteTable(batch)}</details>
    </section>
    <section class="detail-section">
      <h4>批次备注</h4>
      <p class="detail-full-note" data-full-note="true">${escapeHtml(batch.note)}</p>
      <p class="note-length">${batch.note.length} 个字符${batch.note.length >= 300 ? " · 长备注样本" : ""}</p>
    </section>
  `;
}

export function ledgerSummaryHtml(state: LedgerState): string {
  const entries = Object.values(state.entries);
  const counts = ALL_STATUSES.map((status) => ({ status, count: entries.filter((entry) => entry.status === status).length }));
  const handoff = state.cursorBatchId
    ? `第 ${state.handoffStartIndex + 1} 行 · ${escapeHtml(state.cursorBatchId)}`
    : "尚未选择起始行";
  return `
    <div class="ledger-summary-grid">
      <div class="ledger-handoff"><span>下一班起始行</span><strong>${handoff}</strong></div>
      ${counts
        .map(
          ({ status, count }) =>
            `<div class="ledger-count-card status-${status}"><span>${STATUS_LABELS[status]}</span><strong>${count}</strong></div>`,
        )
        .join("")}
    </div>`;
}

export function ledgerListHtml(state: LedgerState, currentRows: readonly RoastBatch[]): string {
  const entries = Object.values(state.entries).sort((left, right) => right.updatedAt.localeCompare(left.updatedAt));
  if (entries.length === 0) {
    return `<div class="ledger-empty"><p>还没有核对结论。</p><p>在表格中选择行内状态，或打开批次详情记录结论；台账会按批次编号保存在本机。</p></div>`;
  }
  const rowIndexById = new Map(currentRows.map((batch, index) => [batch.id, index]));
  return `<ul class="ledger-list">${entries
    .map((entry: LedgerEntry) => {
      const currentIndex = rowIndexById.get(entry.batchId);
      const resolves = currentIndex !== undefined;
      return `
      <li class="ledger-item status-${entry.status}" data-ledger-id="${escapeHtml(entry.batchId)}">
        <div class="ledger-item-main">
          <p class="ledger-id">${escapeHtml(entry.batchId)} <span class="ledger-status-badge">${STATUS_LABELS[entry.status]}</span></p>
          <p class="ledger-bean">${escapeHtml(entry.beanName)} · ${escapeHtml(entry.process)}</p>
          <p class="ledger-meta">记录时第 ${entry.rowPosition} 行 · 交接起始第 ${entry.handoffStartRow} 行 · ${escapeHtml(
            new Date(entry.updatedAt).toLocaleString("zh-CN", { hour12: false }),
          )}${resolves ? "" : " · 当前筛选未包含"}</p>
          ${entry.reviewNote ? `<p class="ledger-note">${escapeHtml(entry.reviewNote)}</p>` : ""}
        </div>
        <button type="button" class="button secondary small" data-locate-id="${escapeHtml(entry.batchId)}"${resolves ? "" : " disabled"}>定位批次</button>
      </li>`;
    })
    .join("")}</ul>`;
}
