export interface NavigationTiming {
  seq: number;
  fromIndex: number;
  toIndex: number;
  batchId: string;
  keyAt: number;
  focusEventAt: number;
  focusCallAt: number;
  renderAt: number;
  layoutStableAt: number;
  frameStableAt: number;
  accessibleToStableMs: number;
  accessibleToFrameMs: number;
  mismatch: boolean;
}

export interface FrameSample {
  at: number;
  gapMs: number;
}

export class FrameMonitor {
  private frameHandle = 0;
  private lastAt: number | null = null;
  readonly gaps: number[] = [];
  readonly samples: FrameSample[] = [];
  running = false;

  start(): void {
    if (this.running) return;
    this.running = true;
    this.lastAt = performance.now();
    const tick = (now: number): void => {
      if (!this.running) return;
      if (this.lastAt !== null) {
        const gap = now - this.lastAt;
        this.gaps.push(gap);
        this.samples.push({ at: now, gapMs: gap });
      }
      this.lastAt = now;
      this.frameHandle = requestAnimationFrame(tick);
    };
    this.frameHandle = requestAnimationFrame(tick);
  }

  stop(): number[] {
    this.running = false;
    if (this.frameHandle) cancelAnimationFrame(this.frameHandle);
    this.frameHandle = 0;
    return [...this.gaps];
  }

  reset(): void {
    this.stop();
    this.gaps.length = 0;
    this.samples.length = 0;
    this.lastAt = null;
  }
}
