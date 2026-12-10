import { auditPage, AUDIT_CAP } from './core';
import type { AuditEntry, BatchResult, CategoryCode, RecordResult } from './core';
import { session } from './session';

export const DEBUG_API_VERSION = '1.0.0';

interface BrowserMemoryLike {
  usedJSHeapSize?: number;
  totalJSHeapSize?: number;
  jsHeapLimit?: number;
}

export interface ApiRecordView {
  index: number;
  recordNo: string;
  recordLine: number;
  rowVerdict: 'pass' | 'quarantine';
  cells: Record<string, string>;
  fieldVerdicts: { field: string; key: string; verdict: 'pass' | 'quarantine'; categories: CategoryCode[] }[];
  reasons: RecordResult['reasons'];
  elapsedMs: number;
}

export interface ApiSnapshot {
  apiVersion: string;
  sourceName: string;
  loadedAt: number | null;
  total: number;
  headers: string[];
  counts: { total: number; pass: number; quarantine: number; fieldViolations: number };
  categoryCounts: Partial<Record<CategoryCode, number>>;
  timing: BatchResult['timing'] | null;
  memory: BrowserMemoryLike | null;
  auditCap: number;
  auditTotal: number;
  auditReturned: number;
  audit: AuditEntry[];
  records: ApiRecordView[];
}

export interface DomAudit {
  fieldCellCount: number;
  elementsInsideFieldCells: { field: string; tag: string }[];
  eventAttributes: { field: string; attribute: string }[];
  forbiddenTagsInFieldCells: string[];
  structureCount: number;
}

function browserMemory(): BrowserMemoryLike | null {
  const memory = (performance as Performance & { memory?: BrowserMemoryLike }).memory;
  return memory ? { ...memory } : null;
}

function toSnapshot(batch: BatchResult | null): ApiSnapshot | null {
  if (!batch) return null;
  return {
    apiVersion: DEBUG_API_VERSION,
    sourceName: batch.sourceName,
    loadedAt: session.getSnapshot().loadedAt,
    total: batch.records.length,
    headers: batch.headers,
    counts: {
      total: batch.records.length,
      pass: batch.passCount,
      quarantine: batch.quarantineCount,
      fieldViolations: batch.fieldViolationCount,
    },
    categoryCounts: batch.categoryCounts,
    timing: batch.timing,
    memory: browserMemory(),
    auditCap: batch.auditCap,
    auditTotal: batch.auditTotal,
    auditReturned: batch.auditEntries.length,
    audit: batch.auditEntries,
    records: batch.records.map((record) => ({
      index: record.index,
      recordNo: record.recordNo,
      recordLine: record.recordLine,
      rowVerdict: record.rowVerdict,
      cells: record.cells,
      fieldVerdicts: record.fields.map((field) => ({
        field: field.field,
        key: field.key,
        verdict: field.verdict,
        categories: field.reasons.map((reason) => reason.category),
      })),
      reasons: record.reasons,
      elapsedMs: record.elapsedMs,
    })),
  };
}

function waitForPaint(): Promise<void> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
  });
}

export function probeRenderedDom(): DomAudit {
  const fieldCells = Array.from(document.querySelectorAll<HTMLElement>('td.field-cell[data-field]'));
  const elementsInsideFieldCells: DomAudit['elementsInsideFieldCells'] = [];
  const eventAttributes: DomAudit['eventAttributes'] = [];
  const forbiddenTags = new Set([
    'script', 'iframe', 'object', 'embed', 'img', 'video', 'audio', 'source', 'svg', 'math',
    'form', 'input', 'button', 'textarea', 'select', 'option', 'link', 'meta', 'style',
    'template', 'canvas', 'noscript', 'base', 'frame', 'frameset', 'portal',
  ]);
  const forbiddenTagsInFieldCells: string[] = [];

  for (const cell of fieldCells) {
    const field = cell.dataset.field ?? '';
    for (const child of Array.from(cell.querySelectorAll('*'))) {
      elementsInsideFieldCells.push({ field, tag: child.tagName.toLowerCase() });
      if (forbiddenTags.has(child.tagName.toLowerCase())) {
        forbiddenTagsInFieldCells.push(child.tagName.toLowerCase());
      }
      for (const attribute of Array.from(child.attributes)) {
        if (/^on/i.test(attribute.name)) eventAttributes.push({ field, attribute: attribute.name });
      }
    }
    for (const attribute of Array.from(cell.attributes)) {
      if (/^on/i.test(attribute.name)) eventAttributes.push({ field, attribute: attribute.name });
    }
  }

  return {
    fieldCellCount: fieldCells.length,
    elementsInsideFieldCells,
    eventAttributes,
    forbiddenTagsInFieldCells,
    structureCount:
      elementsInsideFieldCells.filter((item) => forbiddenTags.has(item.tag)).length + eventAttributes.length,
  };
}

export interface TensileDebugApi {
  apiVersion: string;
  importText: (name: string, text: string) => Promise<ApiSnapshot>;
  loadDataset: (kind: '50' | '500') => Promise<ApiSnapshot>;
  snapshot: () => ApiSnapshot | null;
  getRecord: (index: number) => RecordResult | null;
  getFieldRaw: (index: number, field: string) => { decoded: string; sourceFragment: string } | null;
  getAuditPage: (cursor?: number, limit?: number) => ReturnType<typeof auditPage> | null;
  probeDom: () => DomAudit;
  repeatCheck: () => { ok: boolean; compared: number; mismatches: number } | null;
}

export function installDebugApi(): TensileDebugApi {
  const api: TensileDebugApi = {
    apiVersion: DEBUG_API_VERSION,
    async importText(name, text) {
      await session.importText(name, text);
      await waitForPaint();
      return toSnapshot(session.getSnapshot().batch) as ApiSnapshot;
    },
    async loadDataset(kind) {
      await session.loadDataset(kind);
      await waitForPaint();
      return toSnapshot(session.getSnapshot().batch) as ApiSnapshot;
    },
    snapshot() {
      return toSnapshot(session.getSnapshot().batch);
    },
    getRecord(index) {
      return session.getSnapshot().batch?.records.find((record) => record.index === index) ?? null;
    },
    getFieldRaw(index, field) {
      const state = session.getSnapshot();
      const record = state.batch?.records.find((item) => item.index === index);
      const fieldResult = record?.fields.find((item) => item.field === field);
      if (!record || !fieldResult) return null;
      return {
        decoded: fieldResult.value,
        sourceFragment: state.sourceText.slice(fieldResult.tokenStart, fieldResult.tokenEnd),
      };
    },
    getAuditPage(cursor = 0, limit = AUDIT_CAP) {
      const batch = session.getSnapshot().batch;
      return batch ? auditPage(batch, cursor, limit) : null;
    },
    probeDom() {
      return probeRenderedDom();
    },
    repeatCheck() {
      session.runRepeatCheck();
      return session.getSnapshot().repeatCheck;
    },
  };

  (window as Window & { __TENSILE_PREVIEW__?: TensileDebugApi }).__TENSILE_PREVIEW__ = api;
  return api;
}
