import type { ClsRecord } from "./types";

const MAX_CLS_RECORDS = 2000;

export class ObservationBuffer {
  readonly clsRecords: ClsRecord[] = [];

  constructor() {
    this.installLayoutShiftObserver();
  }

  private installLayoutShiftObserver(): void {
    if (typeof PerformanceObserver === "undefined") return;
    try {
      const observer = new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          const shift = entry as PerformanceEntry & {
            value?: number;
            hadRecentInput?: boolean;
            sources?: { node?: Element | null }[];
          };
          const sources = (shift.sources ?? [])
            .map((source) => {
              const node = source.node;
              if (!node) return "";
              return (
                node.getAttribute?.("data-row-id") ||
                node.getAttribute?.("id") ||
                (node as Element).className?.toString?.() ||
                node.tagName
              );
            })
            .filter(Boolean);
          this.clsRecords.push({
            startTime: entry.startTime,
            value: shift.value ?? 0,
            hadRecentInput: shift.hadRecentInput ?? false,
            sources,
          });
          if (this.clsRecords.length > MAX_CLS_RECORDS) {
            this.clsRecords.splice(0, this.clsRecords.length - MAX_CLS_RECORDS);
          }
        }
      });
      observer.observe({ type: "layout-shift", buffered: true });
    } catch {
      // 测量脚本仍可使用几何采样兜底。
    }
  }

  getClsSince(startTime: number): ClsRecord[] {
    return this.clsRecords.filter((record) => record.startTime >= startTime - 0.01);
  }

  getCls(): ClsRecord[] {
    return [...this.clsRecords];
  }
}

export function percentile(values: readonly number[], percentileValue: number): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((left, right) => left - right);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil((percentileValue / 100) * sorted.length) - 1));
  return sorted[index];
}

export function summarizeLatencies(values: readonly number[]): {
  count: number;
  p50: number;
  p95: number;
  max: number;
  over60: number;
  over80: number;
} {
  return {
    count: values.length,
    p50: Number(percentile(values, 50).toFixed(3)),
    p95: Number(percentile(values, 95).toFixed(3)),
    max: Number(Math.max(0, ...values).toFixed(3)),
    over60: values.filter((value) => value > 60).length,
    over80: values.filter((value) => value > 80).length,
  };
}

export function frameLatencySince(start: number): Promise<number> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => {
      requestAnimationFrame(() => resolve(Number((performance.now() - start).toFixed(3))));
    });
  });
}

export function waitMs(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
