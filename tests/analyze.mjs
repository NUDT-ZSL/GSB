// 从浏览器事件流计算全部硬性指标，全部判定仅依赖真实会话事件与 DOM 观测。
import { expectedTextFor, panelsForScale } from './audit-config.mjs';

export function summarizeScenario(result) {
  const events = result.events;
  const count = (type) => events.filter((event) => event.type === type).length;
  const worker = (type) =>
    events.filter((event) => event.type === 'worker_event' && event.event.type === type).length;

  const readyEvents = events.filter((event) => event.type === 'panel_ready');
  const visits = readyEvents.length;
  const blankVisits = result.panelChecks.filter((check) => check.blank).length;
  const valueMismatches = result.panelChecks.filter((check) => check.valueMismatch).length;
  const invisibleBlocks = result.panelChecks.filter((check) => check.invisible).length;
  const latencies = readyEvents.map((event) => event.latencyMs);
  const maxLatencyMs = latencies.length ? Math.max(...latencies) : 0;
  const p95LatencyMs = percentile(latencies, 95);
  const overDeadline = readyEvents.filter((event) => event.latencyMs > 1500).length;

  // 对象生命周期
  const acquired = count('object_ownership_acquired');
  const invalidated = count('object_invalidated');
  const returned = count('object_ownership_returned');
  const postInvalidationUses = events.filter(
    (event) => event.type === 'object_use' && event.valid === false,
  ).length;
  const transferred = worker('object_transferred');
  const destroyed = worker('object_destroyed');

  // 重算：同一 panel@dataVersion 第二次及以后的 compute 即重算；cache_hit 不算。
  const computeEvents = events
    .filter((event) => event.type === 'worker_event' && event.event.type === 'compute')
    .map((event) => event.event);
  const computeSeen = new Set();
  let coldComputations = 0;
  let recomputations = 0;
  for (const event of computeEvents) {
    const key = `${event.panelId}@${event.dataVersion}`;
    if (computeSeen.has(key)) recomputations += 1;
    else {
      computeSeen.add(key);
      coldComputations += 1;
    }
  }
  const cacheHits = worker('cache_hit');
  const cacheBackends = new Set(
    events
      .filter((event) => event.type === 'worker_event' && event.event.backend)
      .map((event) => event.event.backend),
  );
  const maxResidentObserved = Math.max(
    0,
    ...events
      .filter((event) => event.type === 'worker_event' && typeof event.event.residentEntries === 'number')
      .map((event) => event.event.residentEntries),
    ...events
      .filter((event) => event.type === 'worker_event' && typeof event.event.residentEntriesBeforeLoad === 'number')
      .map((event) => event.event.residentEntriesBeforeLoad),
  );

  // 面板往返：进入已访问过的面板记一次往返。
  const enterEvents = events.filter((event) => event.type === 'panel_enter');
  const seenPanels = new Set();
  let panelRoundTrips = 0;
  const perPanelRoundTrips = {};
  for (const event of enterEvents) {
    if (seenPanels.has(event.panelId)) {
      panelRoundTrips += 1;
      perPanelRoundTrips[event.panelId] = (perPanelRoundTrips[event.panelId] ?? 0) + 1;
    }
    seenPanels.add(event.panelId);
  }

  const cls = result.clsEntries.reduce((sum, entry) => sum + entry.value, 0);
  const maxRectDeltaPx = Math.max(0, ...readyEvents.map((event) => event.rectDeltaPx ?? 0));

  return {
    scenarioId: result.scenarioId,
    scale: result.scale,
    network: result.network,
    viewport: result.viewport,
    order: result.order,
    visits,
    blankVisits,
    valueMismatches,
    invisibleBlocks,
    overDeadline,
    maxLatencyMs: round(maxLatencyMs),
    p95LatencyMs: round(p95LatencyMs),
    transferredObjects: transferred,
    acquiredObjects: acquired,
    invalidatedObjects: invalidated,
    returnedObjects: returned,
    destroyedObjects: destroyed,
    postInvalidationUses,
    missingInvalidation: acquired - invalidated,
    missingReturn: acquired - returned,
    coldComputations,
    recomputations,
    cacheHits,
    cacheBackend: cacheBackends.size ? [...cacheBackends].join('+') : 'IndexedDB',
    maxResidentResultEntriesInWorker: maxResidentObserved,
    panelRoundTrips,
    perPanelRoundTrips,
    duplicateRatio: panelRoundTrips === 0 ? 0 : recomputations / panelRoundTrips,
    cls: round(cls),
    maxRectDeltaPx: round(maxRectDeltaPx),
    consoleErrors: result.consoleErrors,
    pass:
      blankVisits === 0 &&
      valueMismatches === 0 &&
      invisibleBlocks === 0 &&
      overDeadline === 0 &&
      postInvalidationUses === 0 &&
      acquired - invalidated === 0 &&
      acquired - returned === 0 &&
      result.consoleErrors.length === 0,
  };
}

export function buildObjectLifecycles(events) {
  const map = new Map();
  const ensure = (objectId) => {
    if (!map.has(objectId)) {
      map.set(objectId, {
        objectId,
        acquiredAt: null,
        invalidatedAt: null,
        invalidationReason: null,
        returnedAt: null,
        useCount: 0,
        usesAfterInvalidation: 0,
      });
    }
    return map.get(objectId);
  };
  for (const event of events) {
    if (event.type === 'object_ownership_acquired') {
      const item = ensure(event.objectId);
      item.acquiredAt = event.at;
      item.panelId = event.panelId;
      item.key = event.key;
      item.leaseId = event.leaseId;
    } else if (event.type === 'object_invalidated') {
      const item = ensure(event.objectId);
      item.invalidatedAt = event.at;
      item.invalidationReason = event.reason;
    } else if (event.type === 'object_ownership_returned') {
      const item = ensure(event.objectId);
      item.returnedAt = event.at;
    } else if (event.type === 'object_use') {
      const item = ensure(event.objectId);
      item.useCount += 1;
      if (event.valid === false) item.usesAfterInvalidation += 1;
    }
  }
  return [...map.values()];
}

export function verifyReadouts(panelId, readouts) {
  const expected = expectedTextFor(panelId);
  return Object.keys(expected).every((key) => readouts[key] === expected[key]);
}

export function allPanelIds() {
  return panelsForScale('scale3').map((panel) => panel.id);
}

function percentile(values, p) {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.ceil((p / 100) * sorted.length) - 1);
  return sorted[index];
}

function round(value) {
  return Math.round(value * 1_000_000) / 1_000_000;
}
