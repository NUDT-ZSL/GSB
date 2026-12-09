// 与真实浏览器审计脚本（scripts/audit.mjs）约定的只读埋点契约。
// 审计脚本通过 addInitScript 预置 window.__SCHED_AUDIT__ 的 CLS/交互采集器，
// 应用侧只追加生命周期标记，不参与阈值判定。

export interface AuditMark {
  name: string;
  at: number;
  data?: unknown;
}

export interface FeedChunkMark {
  at: number;
  bytes: number;
  cumulativeLines: number;
}

export interface SelectionEventMark {
  at: number;
  id: string;
  source: string;
}

export interface AuditState {
  marks: AuditMark[];
  feedChunks: FeedChunkMark[];
  rowTimes: { id: string; at: number }[];
  selectionEvents: SelectionEventMark[];
  errors: { at: number; message: string }[];
  cls?: {
    total: number;
    entries: Array<{
      value: number;
      startTime: number;
      inWindowTable: boolean;
      descriptor: string;
    }>;
  };
  interactions?: Array<Record<string, unknown>>;
}

declare global {
  interface Window {
    __SCHED_AUDIT__?: AuditState;
    __SCHED_RUNTIME__?: {
      dataset?: string;
      burst?: string;
    feed?: string;
    };
    __SCHED_CATALOG__?: unknown;
  }
}

export function auditState(): AuditState {
  if (typeof window === "undefined") {
    throw new Error("auditState only runs in browser");
  }
  const existing = window.__SCHED_AUDIT__;
  if (existing) {
    existing.marks ??= [];
    existing.feedChunks ??= [];
    existing.rowTimes ??= [];
    existing.selectionEvents ??= [];
    existing.errors ??= [];
    return existing;
  }
  const created: AuditState = {
    marks: [],
    feedChunks: [],
    rowTimes: [],
    selectionEvents: [],
    errors: [],
  };
  window.__SCHED_AUDIT__ = created;
  return created;
}

export function mark(name: string, data?: unknown): void {
  try {
    auditState().marks.push({ name, at: performance.now(), data });
  } catch {
    // 埋点失败不得影响排程功能
  }
}

export function reportError(message: string): void {
  try {
    auditState().errors.push({ at: performance.now(), message });
  } catch {
    // ignore
  }
}
