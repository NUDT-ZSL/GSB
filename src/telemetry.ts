// 运行期遥测：主线程事件按 seq 严格有序，worker 事件包裹在 worker_event 中。
// 审计脚本仅信任该事件流与浏览器实际 DOM，不读取任何内部状态。
export type TelemetryEvent = Record<string, unknown> & { type: string; at: number; seq: number };

type WorkerEnvelope = { type: 'worker_event'; event: Record<string, unknown>; at: number; seq: number };

export class Telemetry {
  private seq = 0;
  private events: TelemetryEvent[] = [];
  private startMark = performance.now();
  readonly scenarioId: string;
  readonly flushListeners: Array<(events: TelemetryEvent[]) => void> = [];

  constructor(scenarioId: string) {
    this.scenarioId = scenarioId;
  }

  now(): number {
    return performance.now() - this.startMark;
  }

  resetClock(): void {
    this.startMark = performance.now();
  }

  record(type: string, payload: Record<string, unknown> = {}): TelemetryEvent {
    const event = { ...payload, type, at: this.now(), seq: this.seq } as TelemetryEvent;
    this.seq += 1;
    this.events.push(event);
    return event;
  }

  workerEvent(event: Record<string, unknown>): WorkerEnvelope {
    return this.record('worker_event', { event }) as WorkerEnvelope;
  }

  snapshot(): TelemetryEvent[] {
    return this.events.slice();
  }

  flush(): TelemetryEvent[] {
    const events = this.snapshot();
    this.record('session_flush', { eventCount: events.length + 1 });
    const flushed = this.snapshot();
    for (const listener of this.flushListeners) listener(flushed);
    return flushed;
  }
}
