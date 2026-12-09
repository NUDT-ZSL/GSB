import type { Batch, CriticalReadability, TraceEvent } from "../types";

export function compareTraceEventsDescending(a: TraceEvent, b: TraceEvent): number {
  if (b.epochMs !== a.epochMs) return b.epochMs - a.epochMs;
  return b.seq - a.seq;
}

export function sortTraceEvents(events: TraceEvent[]): TraceEvent[] {
  return [...events].sort(compareTraceEventsDescending);
}

export function getBatch(batches: Batch[], batchId: string): Batch | undefined {
  return batches.find((batch) => batch.batchId === batchId);
}

export function getDefaultBatch(batches: Batch[]): Batch {
  return batches.find((batch) => batch.items.length > 0) ?? batches[0];
}

export function uniquePackageCount(batch: Batch): number {
  return new Set(batch.items.map((item) => item.packageId)).size;
}

export function summarizeBatch(batch: Batch) {
  const destinationCounts = new Map<string, { name: string; count: number }>();
  for (const item of batch.items) {
    const current = destinationCounts.get(item.destinationCode) ?? {
      name: item.destinationName,
      count: 0
    };
    current.count += 1;
    destinationCounts.set(item.destinationCode, current);
  }
  return {
    itemReferences: batch.items.length,
    uniquePackages: uniquePackageCount(batch),
    destinations: [...destinationCounts.entries()]
      .map(([code, value]) => ({ code, ...value }))
      .sort((a, b) => b.count - a.count || a.code.localeCompare(b.code))
  };
}

export function checkCriticalReadability(root: ParentNode = document): CriticalReadability {
  const missing: string[] = [];
  const overview = root.querySelector<HTMLElement>('[data-testid="critical-overview"]');
  if (!overview || overview.dataset.ready !== "true") missing.push("critical-overview-ready");

  const batchId = root.querySelector<HTMLElement>('[data-testid="batch-id"]')?.textContent?.trim();
  if (!batchId) missing.push("batch-id");

  const attribution = root.querySelector<HTMLElement>('[data-testid="batch-attribution"]')?.textContent?.trim();
  if (!attribution || attribution.length < 12) missing.push("batch-attribution");

  const itemSummary = root.querySelector<HTMLElement>('[data-testid="item-summary"]');
  const itemCountText = itemSummary?.querySelector<HTMLElement>('[data-testid="item-count"]')?.textContent?.trim() ?? "";
  const itemCount = Number(itemCountText.match(/\d+/)?.[0] ?? -1);
  if (!itemSummary || itemCount < 0) missing.push("item-summary");

  const emptyState = root.querySelector<HTMLElement>('[data-testid="empty-batch-state"]');
  const itemRows = root.querySelectorAll<HTMLElement>('[data-testid="batch-item-row"]').length;
  if (itemCount === 0 && !emptyState) missing.push("empty-batch-state");
  if (itemCount > 0 && itemRows === 0) missing.push("batch-item-rows");

  const dockRows = root.querySelectorAll<HTMLElement>('[data-testid="dock-zone-row"]').length;
  const dockSummary = root.querySelector<HTMLElement>('[data-testid="dock-status-summary"]');
  if (!dockSummary || dockRows === 0) missing.push("dock-status");

  const buildId = root.querySelector<HTMLElement>('[data-testid="build-id"]')?.textContent?.trim();
  if (!buildId || buildId === "local-dev") missing.push("build-id");

  const viewportCheck = (element: Element | null): boolean => {
    if (!element) return false;
    const rect = element.getBoundingClientRect();
    const style = window.getComputedStyle(element);
    return (
      rect.width > 80 &&
      rect.height > 12 &&
      style.visibility !== "hidden" &&
      style.display !== "none" &&
      Number.parseFloat(style.opacity || "1") > 0.05
    );
  };

  for (const selector of [
    '[data-testid="batch-id"]',
    '[data-testid="batch-attribution"]',
    '[data-testid="item-summary"]',
    '[data-testid="dock-status-summary"]'
  ]) {
    if (!viewportCheck(root.querySelector(selector))) missing.push(`visible:${selector}`);
  }

  return {
    ready: missing.length === 0,
    missing,
    itemCount: Number.isFinite(itemCount) ? itemCount : 0,
    dockCount: dockRows
  };
}

export function p95(values: number[]): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.ceil(sorted.length * 0.95) - 1;
  return sorted[Math.max(0, index)];
}

export function median(values: number[]): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}
