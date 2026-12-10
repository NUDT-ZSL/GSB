import type { NavigationSample, ResourceSample } from './types';

declare global {
  interface Performance {
    memory?: {
      usedJSHeapSize: number;
      totalJSHeapSize: number;
      jsHeapSizeLimit: number;
    };
  }
}

const RELEVANT_RESOURCE = /\.(?:js|css|svg|png|jpe?g|webp|avif|woff2?|json)(?:\?|$)/i;
const NAVIGATION_RESOURCE = /\/data\/materials\/|\/assets\/|\/images\//;

export class Telemetry {
  private readonly navigations: NavigationSample[] = [];
  private readonly seen = new Set<string>();
  private readonly allResources: ResourceSample[] = [];
  private navigationId = 0;
  private cls = 0;
  private maxCls = 0;
  private observer: PerformanceObserver | null = null;
  private layoutObserver: PerformanceObserver | null = null;

  constructor() {
    this.startNavigation('initial', false);
    this.observeResources();
    this.observeLayout();
  }

  private observeResources(): void {
    if (!('PerformanceObserver' in window)) return;
    try {
      this.observer = new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          if (!(entry instanceof PerformanceResourceTiming)) continue;
          if (!RELEVANT_RESOURCE.test(entry.name) && !NAVIGATION_RESOURCE.test(entry.name)) continue;
          const repeated = this.seen.has(entry.name);
          this.seen.add(entry.name);
          const sample: ResourceSample = {
            url: entry.name,
            initiatorType: entry.initiatorType,
            transferSize: entry.transferSize,
            encodedBodySize: entry.encodedBodySize,
            decodedBodySize: entry.decodedBodySize,
            navigation: this.navigationId,
            repeated,
            at: performance.now(),
          };
          this.allResources.push(sample);
          this.navigations.at(-1)?.resources.push(sample);
        }
      });
      this.observer.observe({ type: 'resource', buffered: true });
    } catch {
      // Resource Timing is optional; the UI remains usable without it.
    }
  }

  private observeLayout(): void {
    if (!('PerformanceObserver' in window)) return;
    try {
      this.layoutObserver = new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          const shift = entry as PerformanceEntry & { value?: number; hadRecentInput?: boolean };
          if (shift.hadRecentInput) continue;
          this.cls += shift.value ?? 0;
          this.maxCls = Math.max(this.maxCls, this.cls);
        }
      });
      this.layoutObserver.observe({ type: 'layout-shift', buffered: true });
    } catch {
      // Layout Instability API is not available in every browser.
    }
  }

  startNavigation(kind: string, closePrevious = true): number {
    if (closePrevious) {
      const previous = this.navigations.at(-1);
      if (previous && previous.endedAt === null) previous.endedAt = performance.now();
    }
    this.navigationId += 1;
    this.navigations.push({
      id: this.navigationId,
      kind,
      startedAt: performance.now(),
      endedAt: null,
      resources: [],
      restoredAt: null,
    });
    return this.navigationId;
  }

  markRestored(): void {
    const current = this.navigations.at(-1);
    if (!current) return;
    const mark = () => {
      current.restoredAt = performance.now();
      current.endedAt = performance.now();
      performance.mark(`catalog-restored-${current.id}`);
    };
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(() => requestAnimationFrame(mark));
    } else {
      mark();
    }
  }

  closeCurrent(): void {
    const current = this.navigations.at(-1);
    if (current && current.endedAt === null) current.endedAt = performance.now();
  }

  snapshot() {
    const current = this.navigations.at(-1);
    const repeated = current?.resources.filter((entry) => entry.repeated) ?? [];
    const repeatedBytes = repeated.reduce((sum, entry) => sum + entry.transferSize, 0);
    const totalBytes = current?.resources.reduce((sum, entry) => sum + entry.transferSize, 0) ?? 0;
    const currentNav = current
      ? {
          id: current.id,
          kind: current.kind,
          resourceCount: current.resources.length,
          repeatedCount: repeated.length,
          repeatedBytes,
          totalBytes,
          repeatedRatio: totalBytes > 0 ? repeatedBytes / totalBytes : 0,
          firstReadableFrameMs:
            current.restoredAt === null ? null : Math.max(0, current.restoredAt - current.startedAt),
        }
      : null;
    const restoredDurations = this.navigations
      .filter((nav) => nav.restoredAt !== null)
      .map((nav) => (nav.restoredAt ?? nav.startedAt) - nav.startedAt);

    return {
      currentNavigation: currentNav,
      restoredSamplesMs: restoredDurations,
      cumulativeLayoutShift: this.cls,
      maxCumulativeLayoutShift: this.maxCls,
      resourceCount: this.allResources.length,
      transferredBytes: this.allResources.reduce((sum, entry) => sum + entry.transferSize, 0),
      heap: performance.memory
        ? {
            usedBytes: performance.memory.usedJSHeapSize,
            totalBytes: performance.memory.totalJSHeapSize,
            limitBytes: performance.memory.jsHeapSizeLimit,
          }
        : null,
    };
  }

  reset(): void {
    this.cls = 0;
    this.maxCls = 0;
  }
}
