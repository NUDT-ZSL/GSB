import type { ExhibitMetrics, SwitchMetric, ZoomMetric } from "./types";

const SWITCH_LIMIT = 96;
const ZOOM_LIMIT = 256;

export class Metrics {
  private switches: SwitchMetric[] = [];
  private zoomSamples: ZoomMetric[] = [];
  private interactiveAt: number | null = null;
  private initial: SwitchMetric | null = null;

  readonly data: ExhibitMetrics = {
    dataset: "base",
    version: "",
    navigationStart: performance.timeOrigin,
    interactiveAt: null,
    initial: null,
    switches: [],
    zoom: [],
    cache: { networkBytes: 0, cacheHits: 0, networkFetches: 0 },
    memorySample: null
  };

  configure(dataset: string, version: string): void {
    this.data.dataset = dataset;
    this.data.version = version;
  }

  markInteractive(metric: SwitchMetric): void {
    this.initial = metric;
    this.interactiveAt = performance.now();
    this.data.initial = metric;
    this.data.interactiveAt = this.interactiveAt;
    this.data.memorySample = readMemory();
    this.publish();
  }

  addSwitch(metric: SwitchMetric, initial = false): void {
    if (initial) {
      this.initial = metric;
      this.data.initial = metric;
    } else {
      this.switches.push(metric);
      if (this.switches.length > SWITCH_LIMIT) this.switches.shift();
      this.data.switches = this.switches.slice();
    }
    this.publish();
  }

  addZoom(metric: ZoomMetric): void {
    this.zoomSamples.push(metric);
    if (this.zoomSamples.length > ZOOM_LIMIT) this.zoomSamples.shift();
    this.data.zoom = this.zoomSamples.slice();
    this.publish();
  }

  syncCache(stats: { networkBytes: number; cacheHits: number; networkFetches: number }): void {
    this.data.cache = { ...stats };
  }

  sampleMemory(): void {
    this.data.memorySample = readMemory();
  }

  get snapshot(): ExhibitMetrics {
    return {
      ...this.data,
      initial: this.initial,
      switches: this.switches.slice(),
      zoom: this.zoomSamples.slice(),
      cache: { ...this.data.cache }
    };
  }

  private publish(): void {
    (globalThis as { __EXHIBIT_METRICS__?: ExhibitMetrics }).__EXHIBIT_METRICS__ = this.data;
  }
}

function readMemory(): number | null {
  const memory = (performance as Performance & {
    memory?: { usedJSHeapSize?: number };
  }).memory;
  return typeof memory?.usedJSHeapSize === "number" ? memory.usedJSHeapSize : null;
}
