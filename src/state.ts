import type { CatalogFile, DatasetId, RuntimeConfig, WindowRecord } from "./data/types";
import { BASELINE_WINDOWS } from "./data/generated/plan-data";
import { auditState, mark, reportError } from "./audit-hooks";

// ---------- 运行条件（审计脚本可在文档起始注入 __SCHED_RUNTIME__ 切换规模/突发） ----------
export function runtimeConfig(): RuntimeConfig {
  const raw = window.__SCHED_RUNTIME__;
  const dataset: DatasetId = raw?.dataset === "scale3" ? "scale3" : "baseline";
  const burst: RuntimeConfig["burst"] = raw?.burst === "large" ? "large" : "off";
  const feed: RuntimeConfig["feed"] = raw?.feed === "stream" ? "stream" : "embedded";
  return { dataset, burst, feed };
}

// ---------- 选中窗口状态（控件 -> 表格行 / 时间轴 / 详情卡 的唯一数据源） ----------
type SelectionListener = (id: string | null, source: string) => void;

class SelectionStore {
  private selectedId: string | null = null;
  private listeners = new Set<SelectionListener>();

  get id(): string | null {
    return this.selectedId;
  }

  select(id: string, source = "control"): void {
    this.selectedId = id;
    auditState().selectionEvents.push({ at: performance.now(), id, source });
    mark("selection:change", { id, source });
    this.listeners.forEach((listener) => {
      try {
        listener(id, source);
      } catch (error) {
        reportError(String(error));
      }
    });
  }

  subscribe(listener: SelectionListener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

export const selectionStore = new SelectionStore();

// ---------- 首屏流式窗口馈源（JSONL，逐记录增量渲染） ----------
type RecordListener = (record: WindowRecord, index: number) => void;

const windows: WindowRecord[] = [];
const recordListeners = new Set<RecordListener>();
let feedPromise: Promise<WindowRecord[]> | null = null;
let feedStarted = false;
let firstContentResolved = false;
const firstContentWaiters: Array<() => void> = [];

export function onWindowRecord(listener: RecordListener): () => void {
  recordListeners.add(listener);
  return () => recordListeners.delete(listener);
}

export function getWindows(): readonly WindowRecord[] {
  return windows;
}

export function whenFirstContent(): Promise<void> {
  if (firstContentResolved) return Promise.resolve();
  return new Promise<void>((resolve) => firstContentWaiters.push(resolve));
}

function resolveFirstContent(): void {
  if (firstContentResolved) return;
  firstContentResolved = true;
  while (firstContentWaiters.length) firstContentWaiters.shift()!();
}

export function ensureWindows(): Promise<WindowRecord[]> {
  if (feedPromise) return feedPromise;
  const config = runtimeConfig();

  // 基线：关键窗口计划已内联在首屏入口脚本中，执行即可同步渲染，避免低带宽串行请求。
  // 审计可用 __SCHED_RUNTIME__.feed='stream' 强制走 JSONL，作为规模扩展比例的同传输对照。
  if (config.dataset === "baseline" && config.feed === "embedded") {
    mark("feed:embedded", { count: BASELINE_WINDOWS.length });
    for (const record of BASELINE_WINDOWS) {
      windows.push(record);
      auditState().rowTimes.push({ id: record.id, at: performance.now() });
    }
    resolveFirstContent();
    feedPromise = Promise.resolve(windows);
    mark("feed:done", { count: windows.length, embedded: true });
    return feedPromise;
  }

  // 三倍规模：走 JSONL 分块流（审计可注入 ?burst=large 模拟更大突发块到达）。
  const url = `/data/windows.${config.dataset}.jsonl${config.burst === "large" ? "?burst=large" : ""}`;
  feedStarted = true;
  mark("feed:request", { url, dataset: config.dataset, burst: config.burst });

  feedPromise = (async () => {
    const response = await fetch(url, { headers: { Accept: "application/x-ndjson" } });
    if (!response.ok || !response.body) {
      throw new Error(`窗口馈源加载失败 HTTP ${response.status}`);
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    let lineCount = 0;

    const consumeLine = (line: string): void => {
      const trimmed = line.trim();
      if (!trimmed) return;
      const record = JSON.parse(trimmed) as WindowRecord;
      windows.push(record);
      lineCount += 1;
      auditState().rowTimes.push({ id: record.id, at: performance.now() });
      recordListeners.forEach((listener) => listener(record, windows.length - 1));
    };

    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buffer += decoder.decode(chunk.value, { stream: true });
      auditState().feedChunks.push({
        at: performance.now(),
        bytes: chunk.value.byteLength,
        cumulativeLines: lineCount,
      });
      let newlineIndex = buffer.indexOf("\n");
      while (newlineIndex >= 0) {
        consumeLine(buffer.slice(0, newlineIndex));
        buffer = buffer.slice(newlineIndex + 1);
        newlineIndex = buffer.indexOf("\n");
      }
      if (lineCount > 0) resolveFirstContent();
    }
    const tail = decoder.decode();
    buffer += tail;
    if (buffer.trim()) consumeLine(buffer);
    resolveFirstContent();
    mark("feed:done", { count: windows.length, lines: lineCount });
    return windows;
  })();

  feedPromise.catch((error: unknown) => {
    reportError(`feed: ${String(error)}`);
    mark("feed:error", { message: String(error) });
    // 允许路由在失败后重试一次
    feedPromise = null;
    feedStarted = false;
  });

  return feedPromise;
}

export function wasFeedStarted(): boolean {
  return feedStarted;
}

// ---------- 目标目录全量资源（首屏可读之后才请求） ----------
let catalogPromise: Promise<CatalogFile> | null = null;

export function loadFullCatalog(): Promise<CatalogFile> {
  if (catalogPromise) return catalogPromise;
  const { dataset } = runtimeConfig();
  const url = `/data/targets-full.${dataset}.json`;
  mark("catalog:request", { url });
  catalogPromise = fetch(url)
    .then((response) => {
      if (!response.ok) throw new Error(`目标目录加载失败 HTTP ${response.status}`);
      return response.json() as Promise<CatalogFile>;
    })
    .then((file) => {
      window.__SCHED_CATALOG__ = file;
      mark("catalog:loaded", { count: file.count });
      document.dispatchEvent(new CustomEvent<CatalogFile>("sched:catalog", { detail: file }));
      return file;
    })
    .catch((error: unknown) => {
      reportError(`catalog: ${String(error)}`);
      mark("catalog:error", { message: String(error) });
      throw error;
    });
  return catalogPromise;
}

// ---------- 首屏可读正文出现后的后台增强：图表区脚本 + 全量目录 ----------
export function scheduleLateEnhancements(): void {
  const kick = (): void => {
    mark("late:kickoff");
    void import("./charts/full-chart.js")
      .then((module) => {
        mark("late:chart-script-loaded");
        try {
          module.mountFullCharts(document);
        } catch (error) {
          reportError(`chart-mount: ${String(error)}`);
        }
      })
      .catch((error: unknown) => reportError(`chart-script: ${String(error)}`));

    void loadFullCatalog().catch(() => undefined);
  };

  if (typeof requestIdleCallback === "function") {
    requestIdleCallback(kick, { timeout: 500 });
  } else {
    window.setTimeout(kick, 60);
  }
}
