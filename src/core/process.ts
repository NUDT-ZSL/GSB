import { parseCsv, type CsvDocument, type CsvRecord } from './csv';
import { detectFieldReasons } from './classify';
import { AUDIT_CAP, fieldLabel, resolveFieldKey } from './spec';
import type {
  AuditEntry,
  BatchResult,
  CategoryCode,
  FieldResult,
  RecordResult,
  Reason,
  TimingStats,
} from './types';

function percentile(sortedAsc: number[], ratio: number): number {
  if (sortedAsc.length === 0) return 0;
  const position = Math.min(sortedAsc.length - 1, Math.max(0, Math.ceil(ratio * sortedAsc.length) - 1));
  return sortedAsc[position];
}

export function summarizeTimings(values: number[]): TimingStats {
  const sorted = [...values].sort((a, b) => a - b);
  const total = values.reduce((sum, value) => sum + value, 0);
  return {
    count: values.length,
    totalMs: total,
    meanMs: values.length ? total / values.length : 0,
    p50Ms: percentile(sorted, 0.5),
    p95Ms: percentile(sorted, 0.95),
    p99Ms: percentile(sorted, 0.99),
    maxMs: sorted.length ? sorted[sorted.length - 1] : 0,
    minMs: sorted.length ? sorted[0] : 0,
  };
}

function evaluateRecord(
  index: number,
  headers: string[],
  record: CsvRecord,
): RecordResult {
  const cells: Record<string, string> = {};
  const fieldResults: FieldResult[] = [];
  const rowReasons: Reason[] = [];

  headers.forEach((header, columnIndex) => {
    const parsed = record.fields[columnIndex];
    const value = parsed?.value ?? '';
    cells[header] = value;
    const label = fieldLabel(header);
    const reasons = detectFieldReasons(label, value);
    const fieldResult: FieldResult = {
      field: header,
      key: resolveFieldKey(header),
      value,
      verdict: reasons.length > 0 ? 'quarantine' : 'pass',
      reasons,
      tokenStart: parsed?.tokenStart ?? 0,
      tokenEnd: parsed?.tokenEnd ?? 0,
    };
    fieldResults.push(fieldResult);
    for (const reason of reasons) {
      rowReasons.push({ ...reason, field: header });
    }
  });

  const recordNoHeader = headers.find((header) => resolveFieldKey(header) === 'recordNo');
  const recordNo = (recordNoHeader ? cells[recordNoHeader] : '') || `ROW-${String(index).padStart(4, '0')}`;

  return {
    index,
    recordNo,
    recordLine: record.startLine,
    headers,
    cells,
    fields: fieldResults,
    rowVerdict: rowReasons.length > 0 ? 'quarantine' : 'pass',
    reasons: rowReasons,
    elapsedMs: 0,
  };
}

export function processDocument(document: CsvDocument, sourceName: string, textLength: number): BatchResult {
  const records: RecordResult[] = [];
  const latencies: number[] = [];
  const categoryCounts: Partial<Record<CategoryCode, number>> = {};
  const auditAll: AuditEntry[] = [];
  let fieldViolationCount = 0;

  document.records.forEach((record, recordIndex) => {
    const index = recordIndex + 1;
    const begin = globalThis.performance?.now?.() ?? Date.now();
    const result = evaluateRecord(index, document.headers, record);
    const end = globalThis.performance?.now?.() ?? Date.now();
    result.elapsedMs = end - begin;
    latencies.push(result.elapsedMs);
    records.push(result);

    for (const field of result.fields) {
      if (field.verdict === 'quarantine') fieldViolationCount += 1;
      for (const reason of field.reasons) {
        categoryCounts[reason.category] = (categoryCounts[reason.category] ?? 0) + 1;
        auditAll.push({
          cursor: auditAll.length,
          index: result.index,
          recordNo: result.recordNo,
          field: reason.field,
          category: reason.category,
          message: reason.message,
          evidence: reason.evidence,
        });
      }
    }
  });
  const passCount = records.filter((record) => record.rowVerdict === 'pass').length;
  const quarantineCount = records.length - passCount;

  return {
    sourceName,
    textLength,
    headers: document.headers,
    records,
    timing: summarizeTimings(latencies),
    passCount,
    quarantineCount,
    fieldViolationCount,
    categoryCounts,
    auditEntries: auditAll.slice(0, AUDIT_CAP),
    auditAll,
    auditTotal: auditAll.length,
    auditCap: AUDIT_CAP,
  };
}

export function processCsv(sourceText: string, sourceName = 'import.csv'): BatchResult {
  const document = parseCsv(sourceText);
  return processDocument(document, sourceName, sourceText.length);
}

export function auditPage(batch: BatchResult, cursor = 0, limit = AUDIT_CAP): {
  entries: AuditEntry[];
  total: number;
  cap: number;
  nextCursor: number | null;
} {
  const pageSize = Math.min(Math.max(1, Math.floor(limit)), AUDIT_CAP);
  const start = Math.max(0, Math.floor(cursor));
  const entries = batch.auditAll.slice(start, start + pageSize);
  const next = start + entries.length < batch.auditAll.length ? start + entries.length : null;
  return { entries, total: batch.auditTotal, cap: AUDIT_CAP, nextCursor: next };
}
