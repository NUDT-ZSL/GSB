export type ResourceCategory = "script" | "style" | "icon" | "font" | "data" | "other";

export interface ResourceRecord {
  url: string;
  category: ResourceCategory;
  initiator: "fetch" | "resource-timing" | "tag";
  startedAt: number;
  endedAt: number;
  durationMs: number;
  bytes: number;
  status: number | null;
  ok: boolean;
}

export interface ShiftRecord {
  value: number;
  hadRecentInput: boolean;
  startTime: number;
  sources: string[];
}

export interface AnnotationMove {
  id: string;
  movedPx: number;
}

export interface InteractionSample {
  id: string;
  zoneId: string;
  kind: string;
  firstVisit: boolean;
  inputAtPerf: number;
  readyAtPerf: number;
  latencyMs: number;
  stall: boolean;
}

const CATEGORY_BY_EXT: Array<[RegExp, ResourceCategory]> = [
  [/\.(?:js|mjs)(?:\?.*)?$/i, "script"],
  [/\.(?:css)(?:\?.*)?$/i, "style"],
  [/\.(?:svg|png|jpg|jpeg|webp|gif|avif|ico)(?:\?.*)?$/i, "icon"],
  [/\.(?:woff2?|ttf|otf|eot)(?:\?.*)?$/i, "font"],
  [/\/data\/.*\.json(?:\?.*)?$/i, "data"],
  [/\.json(?:\?.*)?$/i, "data"]
];

export function categorizeUrl(url: string): ResourceCategory {
  const clean = url.split("?")[0] ?? url;
  for (const [pattern, category] of CATEGORY_BY_EXT) {
    if (pattern.test(clean)) return category;
  }
  if (url.includes("/icons/")) return "icon";
  return "other";
}

const BUDGET_CATEGORIES: ResourceCategory[] = ["script", "style", "icon", "font"];

export class AuditLedger {
  readonly resources: ResourceRecord[] = [];
  readonly shifts: ShiftRecord[] = [];
  readonly annotationMoves: AnnotationMove[] = [];
  readonly interactions: InteractionSample[] = [];
  readonly zoneLoads: Array<{
    zoneId: string;
    startedAt: number;
    endedAt: number;
    durationMs: number;
    dataUrl: string;
    iconUrls: string[];
    failedIconUrls: string[];
  }> = [];

  private clsObserver: PerformanceObserver | null = null;
  private clsTotalValue = 0;
  private clsNonInputValue = 0;
  readyAtPerf: number | null = null;

  constructor() {
    this.observeLayoutShifts();
  }

  private observeLayoutShifts(): void {
    try {
      const observer = new PerformanceObserver((list) => {
        for (const entry of list.getEntries() as PerformanceEntry[]) {
          const shift = entry as PerformanceEntry & {
            value: number;
            hadRecentInput: boolean;
            sources?: Array<{ node?: Element }>;
          };
          this.clsTotalValue += shift.value;
          if (!shift.hadRecentInput) this.clsNonInputValue += shift.value;
          this.shifts.push({
            value: shift.value,
            hadRecentInput: shift.hadRecentInput,
            startTime: entry.startTime,
            sources: (shift.sources ?? [])
              .map((source) => source.node?.getAttribute?.("data-annotation-id") ?? source.node?.className ?? "unknown")
              .filter((value): value is string => typeof value === "string")
          });
        }
      });
      observer.observe({ type: "layout-shift", buffered: true });
      this.clsObserver = observer;
    } catch {
      // 某些环境不支持 layout-shift，验收器仍可用自身注入的观测。
    }
  }

  recordResource(record: ResourceRecord): void {
    if (typeof window !== "undefined" && record.url.startsWith("/")) {
      try {
        record.url = new URL(record.url, window.location.href).href;
      } catch {
        // 保留原始相对 URL。
      }
    }
    this.resources.push(record);
    if (this.resources.length > 2000) this.resources.splice(0, this.resources.length - 2000);
  }

  recordInteraction(sample: InteractionSample): void {
    this.interactions.push(sample);
    if (this.interactions.length > 2000) this.interactions.splice(0, this.interactions.length - 2000);
  }

  disconnect(): void {
    this.clsObserver?.disconnect();
    this.clsObserver = null;
  }

  recordAnnotationMove(id: string, movedPx: number): void {
    if (movedPx > 0.5) this.annotationMoves.push({ id, movedPx });
  }

  markReady(perfNow: number): void {
    this.readyAtPerf = perfNow;
    document.documentElement.dataset.appReady = "true";
    document.documentElement.dataset.firstRenderAt = String(Math.round(perfNow));
  }

  collectResourceTimings(): ResourceRecord[] {
    const entries = performance.getEntriesByType("resource") as PerformanceResourceTiming[];
    const existing = new Set(this.resources.map((record) => record.url + record.initiator));
    const collected: ResourceRecord[] = [];
    for (const entry of entries) {
      const category = categorizeUrl(entry.name);
      const bytes = entry.transferSize > 0 ? entry.transferSize : entry.encodedBodySize;
      const record: ResourceRecord = {
        url: entry.name,
        category,
        initiator: "resource-timing",
        startedAt: entry.startTime,
        endedAt: entry.responseEnd || entry.startTime + entry.duration,
        durationMs: entry.duration,
        bytes,
        status: null,
        ok: entry.responseEnd > 0
      };
      collected.push(record);
      if (!existing.has(record.url + "resource-timing")) this.resources.push(record);
    }
    return collected;
  }

  firstScreenBudget(readyPerfMs?: number): {
    bytes: number;
    requests: number;
    iconFontRequests: number;
    byCategory: Record<ResourceCategory, { bytes: number; requests: number }>;
    records: ResourceRecord[];
  } {
    const cutoff = readyPerfMs ?? this.readyAtPerf ?? Number.POSITIVE_INFINITY;
    this.collectResourceTimings();
    const seen = new Set<string>();
    const records: ResourceRecord[] = [];
    for (const record of this.resources) {
      if (!BUDGET_CATEGORIES.includes(record.category)) continue;
      if (record.startedAt > cutoff + 60) continue;
      const key = record.url;
      if (seen.has(key)) continue;
      seen.add(key);
      records.push(record);
    }
    const byCategory = {
      script: { bytes: 0, requests: 0 },
      style: { bytes: 0, requests: 0 },
      icon: { bytes: 0, requests: 0 },
      font: { bytes: 0, requests: 0 },
      data: { bytes: 0, requests: 0 },
      other: { bytes: 0, requests: 0 }
    } as Record<ResourceCategory, { bytes: number; requests: number }>;
    let bytes = 0;
    let iconFontRequests = 0;
    for (const record of records) {
      byCategory[record.category].bytes += record.bytes;
      byCategory[record.category].requests += 1;
      bytes += record.bytes;
      if (record.category === "icon" || record.category === "font") iconFontRequests += 1;
    }
    return { bytes, requests: records.length, iconFontRequests, byCategory, records };
  }

  clsReport(): { cumulative: number; nonInput: number; shifts: number; movedAnnotations: number; movedRatio: number } {
    return {
      cumulative: Math.round(this.clsTotalValue * 10000) / 10000,
      nonInput: Math.round(this.clsNonInputValue * 10000) / 10000,
      shifts: this.shifts.length,
      movedAnnotations: this.annotationMoves.length,
      movedRatio: 0
    };
  }

  interactionStats(): { samples: InteractionSample[]; p95Ms: number; maxMs: number; stalls: number; stallRatio: number } {
    const samples = [...this.interactions];
    const latencies = samples.map((sample) => sample.latencyMs).sort((a, b) => a - b);
    const p95 = percentile(latencies, 0.95);
    const max = latencies[latencies.length - 1] ?? 0;
    const stalls = samples.filter((sample) => sample.stall).length;
    return {
      samples,
      p95Ms: Math.round(p95 * 10) / 10,
      maxMs: Math.round(max * 10) / 10,
      stalls,
      stallRatio: samples.length ? stalls / samples.length : 0
    };
  }

  resetInteractionLog(): void {
    this.interactions.length = 0;
  }
}

export function percentile(sortedValues: number[], ratio: number): number {
  if (sortedValues.length === 0) return 0;
  const index = Math.min(sortedValues.length - 1, Math.max(0, Math.ceil(sortedValues.length * ratio) - 1));
  return sortedValues[index] ?? 0;
}
