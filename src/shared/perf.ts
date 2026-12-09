import type { BatchId, ConsoleState } from './types';

export function getConsoleState(page: ConsoleState['page'], batch: BatchId): ConsoleState {
  if (!window.__INSPECTION_CONSOLE__) {
    const state: ConsoleState = {
      page,
      batch,
      ready: false,
      readyAt: 0,
      count: 0,
      interactions: [],
      eventTimings: [],
      cls: 0,
      clsAfterReady: 0,
      readyMarked: false,
      clsWindowStart: 0,
    };
    window.__INSPECTION_CONSOLE__ = state;
    installLayoutShiftTracking(state);
    installEventTiming(state);
  }
  const state = window.__INSPECTION_CONSOLE__;
  state.page = page;
  state.batch = batch;
  return state;
}

function installLayoutShiftTracking(state: ConsoleState): void {
  try {
    const observer = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        const shift = entry as PerformanceEntry & { value?: number; hadRecentInput?: boolean };
        if (shift.hadRecentInput) continue;
        state.cls += shift.value ?? 0;
        if (state.readyMarked && shift.startTime >= state.clsWindowStart) {
          state.clsAfterReady += shift.value ?? 0;
        }
      }
    });
    observer.observe({ type: 'layout-shift', buffered: true } as PerformanceObserverInit);
  } catch {
    // 不支持 LayoutShift 的环境下保持 0，验收以 Chromium 实测为准。
  }
}

function installEventTiming(state: ConsoleState): void {
  try {
    const observer = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (entry.name !== 'click' && entry.name !== 'input' && entry.name !== 'keydown') continue;
        const timing = entry as PerformanceEventTiming;
        state.eventTimings.push({
          name: timing.name,
          duration: Number(timing.duration.toFixed(2)),
          processing: Number((timing.processingEnd - timing.startTime).toFixed(2)),
        });
        if (state.eventTimings.length > 400) state.eventTimings.shift();
      }
    });
    observer.observe({ type: 'event', buffered: true, durationThreshold: 0 } as PerformanceObserverInit);
  } catch {
    // Event Timing 不可用时由交互埋点样本兜底。
  }
}

export function markReady(count: number): void {
  const state = window.__INSPECTION_CONSOLE__;
  if (!state || state.readyMarked) return;
  state.ready = true;
  state.readyAt = performance.now();
  state.count = count;
  state.readyMarked = true;
  state.clsAfterReady = 0;
  state.clsWindowStart = state.readyAt;
  window.dispatchEvent(new CustomEvent('inspection:ready'));
}

// 验收脚本在首屏稳定后调用：开启“可交互后至完整呈现”的干净 CLS 测量窗口。
export function resetClsWindow(): void {
  const state = window.__INSPECTION_CONSOLE__;
  if (!state) return;
  state.clsAfterReady = 0;
  state.clsWindowStart = performance.now();
}

// 包装事件处理：记录从事件分发到下一帧提交的画面更新时延（毫秒）。
export function instrumentHandler<K extends Event>(kind: string, handler: (event: K) => void): (event: K) => void {
  return (event: K) => {
    const start = performance.now();
    handler(event);
    requestAnimationFrame(() => {
      const state = window.__INSPECTION_CONSOLE__;
      const sample = { kind, ms: Number((performance.now() - start).toFixed(3)), at: Number(start.toFixed(2)) };
      if (state) {
        state.interactions.push(sample);
        if (state.interactions.length > 500) state.interactions.shift();
      }
    });
  };
}

export function nextAnimationFrame(): Promise<void> {
  return new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
}
