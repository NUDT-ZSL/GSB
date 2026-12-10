import {
  computeRevealScroll,
  getWindowRange,
  rowHeightForWidth,
  type RevealPlacement,
} from "../core/geometry.ts";
import type { NavigationTiming } from "../core/metrics.ts";
import {
  REVIEW_STATUS_LABELS,
  REVIEW_STATUSES,
  type ReviewStatus,
  type RoastBatch,
} from "../core/types.ts";
import { escapeHtml } from "./dom.ts";

export interface TableNavigationOptions {
  focus?: boolean;
  placement?: RevealPlacement;
  keyAt?: number;
  reason?: string;
}

export interface TableViewSnapshotRow {
  viewIndex: number;
  batchId: string;
  date: string;
  beanName: string;
  process: string;
  inViewport: boolean;
  rect: { top: number; left: number; width: number; height: number };
}

interface TableViewCallbacks {
  onActiveChange?: (index: number, batch: RoastBatch | null, timing: NavigationTiming) => void;
}

function curvePoints(batch: RoastBatch): string {
  const temperatures = batch.curveTemperatures;
  const minimum = Math.min(...temperatures);
  const maximum = Math.max(...temperatures);
  const span = Math.max(1, maximum - minimum);
  const lastIndex = Math.max(1, temperatures.length - 1);
  return temperatures
    .map((temperature, index) => {
      const x = (index / lastIndex) * 116 + 2;
      const y = 30 - ((temperature - minimum) / span) * 26 - 2;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

function statusOptions(selected: ReviewStatus): string {
  return REVIEW_STATUSES.map((status) => {
    const label = REVIEW_STATUS_LABELS[status];
    return `<option value="${status}"${status === selected ? " selected" : ""}>${label}</option>`;
  }).join("");
}

export function rowHtml(batch: RoastBatch, viewIndex: number, status: ReviewStatus): string {
  return `
    <div class="table-row roast-row" role="row" data-row-index="${viewIndex}" data-batch-id="${escapeHtml(
      batch.id,
    )}" data-status="${status}" aria-rowindex="${viewIndex + 2}" tabindex="-1">
      <div class="cell cell-id" role="cell" aria-colindex="1">
        <span class="batch-id-text">${escapeHtml(batch.id)}</span>
        <span class="row-meta">${escapeHtml(batch.shift)} · ${escapeHtml(batch.operator)}</span>
      </div>
      <div class="cell cell-date" role="cell" aria-colindex="2">
        <time datetime="${escapeHtml(batch.date)}">${escapeHtml(batch.date)}</time>
      </div>
      <div class="cell cell-bean" role="cell" aria-colindex="3">
        <span class="bean-name-text">${escapeHtml(batch.beanName)}</span>
        <span class="process-tag">${escapeHtml(batch.process)}</span>
      </div>
      <div class="cell cell-number" role="cell" aria-colindex="4">
        <strong>${batch.greenWeightKg.toFixed(1)}</strong><span class="unit">kg</span>
      </div>
      <div class="cell cell-number" role="cell" aria-colindex="5">
        <strong>${batch.dehydrationRatePct.toFixed(1)}</strong><span class="unit">%</span>
      </div>
      <div class="cell cell-curve" role="cell" aria-colindex="6">
        <svg class="curve-spark" viewBox="0 0 120 32" preserveAspectRatio="none" aria-hidden="true" focusable="false">
          <polyline points="${curvePoints(batch)}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"></polyline>
        </svg>
        <span class="curve-meta" title="${escapeHtml(batch.curveSummary)}">峰 ${batch.peakRiseCpm.toFixed(1)}℃/min · 一爆 ${batch.crackTemperatureC.toFixed(0)}℃</span>
      </div>
      <div class="cell cell-score" role="cell" aria-colindex="7">
        <span class="score-value">${batch.flavorScore.toFixed(1)}</span><span class="score-max">/100</span>
      </div>
      <div class="cell cell-note" role="cell" aria-colindex="8">
        <p class="note-text" title="${escapeHtml(batch.note)}">${escapeHtml(batch.note)}</p>
      </div>
      <div class="cell cell-review" role="cell" aria-colindex="9">
        <select class="status-select" data-action="status" data-batch-id="${escapeHtml(
          batch.id,
        )}" data-row-index="${viewIndex}" aria-label="${escapeHtml(batch.id)} 核对状态">${statusOptions(status)}</select>
        <button type="button" class="detail-button" data-action="detail" data-batch-id="${escapeHtml(
          batch.id,
        )}" data-row-index="${viewIndex}" aria-label="查看 ${escapeHtml(batch.id)} 批次详情">详情</button>
      </div>
    </div>`;
}

export class RoastTableView {
  private readonly scrollElement: HTMLElement;
  private readonly canvasElement: HTMLElement;
  private readonly windowElement: HTMLElement;
  private readonly callbacks: TableViewCallbacks;
  private rows: RoastBatch[] = [];
  private statuses = new Map<string, ReviewStatus>();
  private pool = new Map<number, HTMLElement>();
  private rowHeight = rowHeightForWidth(window.innerWidth);
  private activeIndex = -1;
  private navigationSequence = 0;
  private readonly timings: NavigationTiming[] = [];
  private lastFocusEventAt = 0;
  private lastFocusBatchId: string | null = null;
  private readonly focusInListener: (event: FocusEvent) => void;

  constructor(scrollElement: HTMLElement, canvasElement: HTMLElement, windowElement: HTMLElement, callbacks: TableViewCallbacks = {}) {
    this.scrollElement = scrollElement;
    this.canvasElement = canvasElement;
    this.windowElement = windowElement;
    this.callbacks = callbacks;
    this.focusInListener = (event: FocusEvent) => {
      const target = event.target as Element | null;
      const row = target?.closest<HTMLElement>(".roast-row");
      if (row) {
        this.lastFocusEventAt = event.timeStamp;
        this.lastFocusBatchId = row.dataset.batchId ?? null;
      }
    };
    this.scrollElement.addEventListener("focusin", this.focusInListener, true);
  }

  get rowCount(): number {
    return this.rows.length;
  }

  get renderedCount(): number {
    return this.pool.size;
  }

  get currentActiveIndex(): number {
    return this.activeIndex;
  }

  get activeBatch(): RoastBatch | null {
    return this.activeIndex >= 0 ? this.rows[this.activeIndex] ?? null : null;
  }

  get navigationTimings(): readonly NavigationTiming[] {
    return this.timings;
  }

  setData(rows: readonly RoastBatch[], statuses: ReadonlyMap<string, ReviewStatus>): void {
    this.rows = [...rows];
    this.statuses = new Map(statuses);
    this.pool.forEach((element) => element.remove());
    this.pool.clear();
    this.activeIndex = this.rows.length > 0 ? Math.min(this.activeIndex, this.rows.length - 1) : -1;
    this.canvasElement.style.height = `${this.rows.length * this.rowHeight}px`;
    this.scrollElement.scrollTop = 0;
    this.syncWindow();
  }

  setViewportWidth(width: number): void {
    const nextHeight = rowHeightForWidth(width);
    if (nextHeight === this.rowHeight) return;
    this.rowHeight = nextHeight;
    this.canvasElement.style.height = `${this.rows.length * this.rowHeight}px`;
    this.syncWindow();
  }

  setStatus(batchId: string, status: ReviewStatus): void {
    this.statuses.set(batchId, status);
    for (const element of this.pool.values()) {
      if (element.dataset.batchId !== batchId) continue;
      element.dataset.status = status;
      const select = element.querySelector<HTMLSelectElement>(".status-select");
      if (select && select.value !== status) select.value = status;
    }
  }

  getRowElement(index: number): HTMLElement | null {
    return this.pool.get(index) ?? null;
  }

  focusActive(): void {
    const row = this.getRowElement(this.activeIndex);
    row?.focus({ preventScroll: true });
  }

  getVisibleSnapshot(): TableViewSnapshotRow[] {
    const scrollTop = this.scrollElement.scrollTop;
    const clientHeight = this.scrollElement.clientHeight;
    const range = getWindowRange({
      scrollTop,
      clientHeight,
      rowHeight: this.rowHeight,
      rowCount: this.rows.length,
    });
    if (range.start < 0) return [];
    const result: TableViewSnapshotRow[] = [];
    for (let index = range.firstVisible; index <= range.lastVisible; index += 1) {
      const batch = this.rows[index];
      const element = this.getRowElement(index);
      if (!batch || !element) continue;
      const rect = element.getBoundingClientRect();
      const scrollRect = this.scrollElement.getBoundingClientRect();
      const inViewport =
        rect.top >= scrollRect.top + 48 - 2 &&
        rect.bottom <= scrollRect.bottom + 2 &&
        rect.width > 0 &&
        rect.height >= this.rowHeight - 1;
      result.push({
        viewIndex: index,
        batchId: batch.id,
        date: batch.date,
        beanName: batch.beanName,
        process: batch.process,
        inViewport,
        rect: { top: rect.top, left: rect.left, width: rect.width, height: rect.height },
      });
    }
    return result;
  }

  getVisibleRowCount(): number {
    return Math.max(1, Math.ceil((this.scrollElement.clientHeight - 48) / this.rowHeight));
  }

  navigate(index: number, options: TableNavigationOptions = {}): NavigationTiming | null {
    if (this.rows.length === 0) return null;
    const to = Math.max(0, Math.min(this.rows.length - 1, Math.trunc(index)));
    const from = this.activeIndex;
    const batch = this.rows[to] as RoastBatch;
    const keyAt = options.keyAt ?? performance.now();
    const nextScroll = computeRevealScroll({
      index: to,
      scrollTop: this.scrollElement.scrollTop,
      clientHeight: this.scrollElement.clientHeight,
      rowHeight: this.rowHeight,
      rowCount: this.rows.length,
      placement: options.placement ?? "nearest",
    });
    this.scrollElement.scrollTop = nextScroll;
    this.syncWindow();

    const rowElement = this.pool.get(to);
    this.activeIndex = to;
    this.updateActiveAttributes();

    let focusCallAt = performance.now();
    if (options.focus !== false && rowElement) {
      rowElement.focus({ preventScroll: true });
      focusCallAt = performance.now();
    }
    const focusEventAt = this.lastFocusBatchId === batch.id && this.lastFocusEventAt > 0 ? this.lastFocusEventAt : focusCallAt;

    const rect = rowElement?.getBoundingClientRect();
    const scrollRect = this.scrollElement.getBoundingClientRect();
    const visibleNow = Boolean(
      rect &&
        rect.width > 0 &&
        Math.abs(rect.height - this.rowHeight) <= 1 &&
        rect.top >= scrollRect.top + 48 - 2 &&
        rect.bottom <= scrollRect.bottom + 2,
    );
    const focusedNow = rowElement ? document.activeElement === rowElement : false;
    const layoutStableAt = performance.now();
    const timing: NavigationTiming = {
      seq: (this.navigationSequence += 1),
      fromIndex: from,
      toIndex: to,
      batchId: batch.id,
      keyAt,
      focusEventAt,
      focusCallAt,
      renderAt: layoutStableAt,
      layoutStableAt,
      frameStableAt: 0,
      accessibleToStableMs: Math.max(0, layoutStableAt - focusEventAt),
      accessibleToFrameMs: 0,
      mismatch: !visibleNow || !focusedNow,
    };
    this.timings.push(timing);
    if (this.timings.length > 4000) this.timings.splice(0, this.timings.length - 4000);

    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        timing.frameStableAt = performance.now();
        timing.accessibleToFrameMs = Math.max(0, timing.frameStableAt - timing.focusEventAt);
      });
    });

    this.callbacks.onActiveChange?.(to, batch, timing);
    return timing;
  }

  private updateActiveAttributes(): void {
    for (const [index, element] of this.pool) {
      const active = index === this.activeIndex;
      element.classList.toggle("is-active", active);
      element.setAttribute("aria-selected", String(active));
      element.tabIndex = active ? 0 : -1;
    }
  }

  private syncWindow(): void {
    const range = getWindowRange({
      scrollTop: this.scrollElement.scrollTop,
      clientHeight: this.scrollElement.clientHeight,
      rowHeight: this.rowHeight,
      rowCount: this.rows.length,
    });
    if (range.start < 0) {
      for (const element of this.pool.values()) element.remove();
      this.pool.clear();
      return;
    }

    for (const [index, element] of this.pool) {
      if (index < range.start || index > range.end) {
        element.remove();
        this.pool.delete(index);
      }
    }

    for (let index = range.start; index <= range.end; index += 1) {
      const batch = this.rows[index];
      if (!batch) continue;
      let element = this.pool.get(index);
      if (!element) {
        element = document.createElement("div");
        element.innerHTML = rowHtml(batch, index, this.statuses.get(batch.id) ?? "pending").trim();
        const row = element.firstElementChild as HTMLElement | null;
        if (!row) throw new Error("row rendering failed");
        element = row;
        this.pool.set(index, element);
      }
      element.style.transform = `translateY(${index * this.rowHeight}px)`;
      if (element.dataset.rowIndex !== String(index)) element.dataset.rowIndex = String(index);
      this.windowElement.appendChild(element);
    }
    this.updateActiveAttributes();
  }

  dispose(): void {
    this.scrollElement.removeEventListener("focusin", this.focusInListener, true);
    this.pool.forEach((element) => element.remove());
    this.pool.clear();
  }
}
