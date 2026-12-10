// 主线程侧缓存对象租约管理：
// - 每个对象在主线程仅存在于当前面板租约内，离开即先失效再交还 worker。
// - 任何对已失效对象的读取尝试都会被记录为 post-invalidation 使用（底线指标）。
import type { Telemetry } from './telemetry';

export type LeasedObject = {
  objectId: string;
  key: string;
  buffer: ArrayBuffer;
  invalidated: boolean;
  invalidatedAt: number | null;
  returned: boolean;
  useCount: number;
  postInvalidationUses: number;
  acquiredAt: number;
};

export type AcquireResult = {
  panelId: string;
  leaseId: string;
  cacheKey: string;
  cold: boolean;
  dataVersion: number;
  readouts: Array<{ key: string; label: string; unit: string; decimals: number }>;
  objects: LeasedObject[];
};

type RawAcquire = {
  kind: 'acquire_result';
  panelId: string;
  leaseId: string;
  cacheKey: string;
  cold: boolean;
  dataVersion: number;
  readouts: Array<{ key: string; label: string; unit: string; decimals: number }>;
  objects: Array<{ objectId: string; key: string; buffer: ArrayBuffer }>;
};

const decoder = new TextDecoder();

export class WorkerClient {
  private worker: Worker;
  private telemetry: Telemetry;
  private leaseCounter = 0;
  private pending = new Map<string, { resolve: (value: AcquireResult) => void; reject: (reason: unknown) => void }>();

  constructor(telemetry: Telemetry) {
    this.telemetry = telemetry;
    this.worker = new Worker(new URL('./worker/device-worker.ts', import.meta.url), { type: 'module' });
    this.worker.onmessage = (event: MessageEvent) => this.onMessage(event.data as Record<string, unknown>);
  }

  start(): Promise<void> {
    return new Promise((resolve, reject) => {
      const timer = window.setTimeout(() => reject(new Error('worker start timeout')), 5000);
      const original = this.worker.onmessage;
      this.worker.onmessage = (event: MessageEvent) => {
        const data = event.data as Record<string, unknown>;
        if (data.kind === 'worker_ready') {
          window.clearTimeout(timer);
          this.worker.onmessage = original;
          resolve();
          return;
        }
        (original as ((e: MessageEvent) => void) | null)?.call(this.worker, event);
      };
      this.worker.postMessage({ kind: 'ping' });
    });
  }

  private onMessage(data: Record<string, unknown>): void {
    if (data.kind === 'worker_event') {
      this.telemetry.workerEvent(data.event as Record<string, unknown>);
      return;
    }
    if (data.kind === 'acquire_result') {
      const payload = data as unknown as RawAcquire;
      const resolver = this.pending.get(payload.leaseId);
      if (!resolver) return;
      this.pending.delete(payload.leaseId);
      const now = this.telemetry.now();
      const objects = payload.objects.map<LeasedObject>((raw) => ({
        objectId: raw.objectId,
        key: raw.key,
        buffer: raw.buffer,
        invalidated: false,
        invalidatedAt: null,
        returned: false,
        useCount: 0,
        postInvalidationUses: 0,
        acquiredAt: now,
      }));
      for (const object of objects) {
        this.telemetry.record('object_ownership_acquired', {
          objectId: object.objectId,
          panelId: payload.panelId,
          key: object.key,
          leaseId: payload.leaseId,
          dataVersion: payload.dataVersion,
          from: 'worker',
          to: 'main',
        });
      }
      resolver.resolve({ ...payload, objects });
    }
  }

  acquire(panelId: string, requestId: string): Promise<AcquireResult> {
    this.leaseCounter += 1;
    const leaseId = `lease-${this.leaseCounter}`;
    this.telemetry.record('acquire_requested', { panelId, requestId, entryToken: this.leaseCounter });
    return new Promise((resolve, reject) => {
      this.pending.set(leaseId, { resolve, reject });
      this.worker.postMessage({ kind: 'acquire', panelId, leaseId });
    });
  }

  // 读取对象文本：失效后任何读取都会被计数并拒绝返回内容。
  readObject(object: LeasedObject): string | null {
    if (object.invalidated || object.returned) {
      object.postInvalidationUses += 1;
      this.telemetry.record('object_use', {
        objectId: object.objectId,
        key: object.key,
        valid: false,
        invalidatedAt: object.invalidatedAt,
      });
      return null;
    }
    object.useCount += 1;
    this.telemetry.record('object_use', {
      objectId: object.objectId,
      key: object.key,
      valid: true,
      invalidatedAt: null,
    });
    return decoder.decode(object.buffer);
  }

  // 面板离开：先在主线程失效（记录失效时刻），再把所有权交还 worker 销毁。
  release(panelId: string, leaseId: string, objects: LeasedObject[], reason: 'panel_leave' | 'session_flush'): Promise<void> {
    for (const object of objects) {
      if (!object.invalidated) {
        object.invalidated = true;
        object.invalidatedAt = this.telemetry.now();
        this.telemetry.record('object_invalidated', {
          objectId: object.objectId,
          panelId,
          key: object.key,
          reason,
          ownerAtInvalidation: 'main',
        });
      }
    }
    this.telemetry.record('panel_leave', {
      panelId,
      disposition: 'return_to_worker',
      objects: objects.map((object) => object.objectId),
      reason,
    });
    const transferables = objects.map((object) => object.buffer);
    return new Promise((resolve) => {
      const handler = (event: MessageEvent) => {
        const data = event.data as Record<string, unknown>;
        if (data.kind === 'return_ack' && data.leaseId === leaseId) {
          this.worker.removeEventListener('message', handler);
          for (const object of objects) {
            object.returned = true;
            this.telemetry.record('object_ownership_returned', {
              objectId: object.objectId,
              panelId,
              from: 'main',
              to: 'worker',
            });
          }
          resolve();
        }
      };
      this.worker.addEventListener('message', handler);
      this.worker.postMessage(
        {
          kind: 'return',
          panelId,
          leaseId,
          objects: objects.map((object) => ({ objectId: object.objectId, key: object.key, buffer: object.buffer })),
        },
        transferables,
      );
    });
  }
}
