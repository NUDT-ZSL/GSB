interface PendingInput {
  id: number;
  at: number;
  kind: string;
}

export class FrameLatencyRecorder {
  samples: InputLatencySample[] = [];
  private pending = new Map<number, PendingInput>();
  private nextId = 1;

  reset(): void {
    this.samples = [];
    this.pending.clear();
    this.nextId = 1;
  }

  noteInput(kind: string, timestamp?: number): number {
    const id = this.nextId++;
    this.pending.set(id, {
      id,
      kind,
      at: typeof timestamp === 'number' && Number.isFinite(timestamp) ? timestamp : performance.now(),
    });
    return id;
  }

  noteFrame(timestamp?: number): void {
    const frameAt = typeof timestamp === 'number' && Number.isFinite(timestamp) ? timestamp : performance.now();
    for (const pending of this.pending.values()) {
      this.samples.push({
        id: pending.id,
        kind: pending.kind,
        inputAt: pending.at,
        frameAt,
        latencyMs: Math.max(0, frameAt - pending.at),
      });
    }
    this.pending.clear();
  }

  get pendingCount(): number {
    return this.pending.size;
  }

  getStats(thresholdMs: number) {
    const latencies = this.samples.map((sample) => sample.latencyMs).sort((a, b) => a - b);
    const count = latencies.length;
    const percentile = (ratio: number) => {
      if (count === 0) return 0;
      const index = Math.min(count - 1, Math.max(0, Math.ceil(ratio * count) - 1));
      return latencies[index];
    };
    const overThreshold = this.samples.filter((sample) => sample.latencyMs > thresholdMs).length;
    return {
      count,
      p50: percentile(0.5),
      p95: percentile(0.95),
      max: count ? latencies[count - 1] : 0,
      overThreshold,
      overRatio: count ? overThreshold / count : 0,
      samples: [...this.samples],
    };
  }
}

export const frameLatency = new FrameLatencyRecorder();

export function installPerformanceHooks(): void {
  window.__TRAIL_PERF__ = frameLatency;
}

export function nextFrame(callback?: () => void): Promise<number> {
  return new Promise((resolve) => {
    requestAnimationFrame((timestamp) => {
      frameLatency.noteFrame(timestamp);
      callback?.();
      resolve(timestamp);
    });
  });
}
