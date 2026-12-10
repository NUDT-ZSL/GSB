export const TABLE_HEADER_HEIGHT = 48;
export const ROW_HEIGHT_DESKTOP = 92;
export const ROW_HEIGHT_TABLET = 96;
export const VIRTUAL_OVERSCAN = 8;

export interface ViewportGeometry {
  width: number;
  height: number;
  clientHeight: number;
}

export interface WindowRange {
  firstVisible: number;
  lastVisible: number;
  start: number;
  end: number;
}

export function rowHeightForWidth(width: number): number {
  return width <= 1100 ? ROW_HEIGHT_TABLET : ROW_HEIGHT_DESKTOP;
}

export function totalTableHeight(rowCount: number, rowHeight: number): number {
  return TABLE_HEADER_HEIGHT + rowCount * rowHeight;
}

export function maxScrollTop(rowCount: number, rowHeight: number, clientHeight: number): number {
  return Math.max(0, totalTableHeight(rowCount, rowHeight) - clientHeight);
}

export function clampIndex(index: number, rowCount: number): number {
  if (rowCount <= 0) return -1;
  return Math.min(rowCount - 1, Math.max(0, Math.trunc(index)));
}

export function getWindowRange(options: {
  scrollTop: number;
  clientHeight: number;
  rowHeight: number;
  rowCount: number;
  overscan?: number;
}): WindowRange {
  const { scrollTop, clientHeight, rowHeight, rowCount } = options;
  const overscan = options.overscan ?? VIRTUAL_OVERSCAN;
  if (rowCount === 0) return { firstVisible: -1, lastVisible: -1, start: -1, end: -1 };
  const firstVisible = Math.max(0, Math.floor(scrollTop / rowHeight));
  const visibleRowCount = Math.max(1, Math.ceil((clientHeight - TABLE_HEADER_HEIGHT) / rowHeight));
  const lastVisible = Math.min(rowCount - 1, firstVisible + visibleRowCount);
  const start = Math.max(0, firstVisible - overscan);
  const end = Math.min(rowCount - 1, lastVisible + overscan);
  return { firstVisible, lastVisible, start, end };
}

export type RevealPlacement = "nearest" | "center" | "top";

export function computeRevealScroll(options: {
  index: number;
  scrollTop: number;
  clientHeight: number;
  rowHeight: number;
  rowCount: number;
  placement?: RevealPlacement;
  padding?: number;
}): number {
  const { index, scrollTop, clientHeight, rowHeight, rowCount } = options;
  const placement = options.placement ?? "nearest";
  const padding = options.padding ?? 8;
  const clamped = clampIndex(index, rowCount);
  if (clamped < 0) return 0;
  const rowTop = TABLE_HEADER_HEIGHT + clamped * rowHeight;
  const rowBottom = rowTop + rowHeight;
  const maximum = maxScrollTop(rowCount, rowHeight, clientHeight);

  if (placement === "center") {
    return Math.min(maximum, Math.max(0, rowTop + rowHeight / 2 - clientHeight / 2));
  }
  if (placement === "top") {
    return Math.min(maximum, Math.max(0, rowTop - TABLE_HEADER_HEIGHT - padding));
  }

  let next = scrollTop;
  const headerBottomLimit = scrollTop + TABLE_HEADER_HEIGHT + padding;
  const viewportBottomLimit = scrollTop + clientHeight - padding;
  if (rowTop < headerBottomLimit) {
    next = rowTop - TABLE_HEADER_HEIGHT - padding;
  } else if (rowBottom > viewportBottomLimit) {
    next = rowBottom - clientHeight + padding;
  }
  return Math.min(maximum, Math.max(0, next));
}

export function percentile(sortedValues: readonly number[], ratio: number): number {
  if (sortedValues.length === 0) return Number.NaN;
  const sorted = [...sortedValues].sort((left, right) => left - right);
  const position = Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * ratio) - 1));
  return sorted[position] as number;
}

export interface DurationSummary {
  count: number;
  p50: number;
  p95: number;
  max: number;
  overThresholdCount: number;
  threshold: number;
  perHundredOverThreshold: number;
}

export function summarizeDurations(values: readonly number[], threshold: number, rowsPerSample = values.length): DurationSummary {
  const sorted = [...values].sort((left, right) => left - right);
  const overThresholdCount = values.filter((value) => value > threshold).length;
  const hundredUnits = Math.max(1, rowsPerSample / 100);
  return {
    count: values.length,
    p50: percentile(sorted, 0.5),
    p95: percentile(sorted, 0.95),
    max: sorted.at(-1) ?? 0,
    overThresholdCount,
    threshold,
    perHundredOverThreshold: overThresholdCount / hundredUnits,
  };
}
