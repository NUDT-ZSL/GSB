export { parseCsv, serializeCsv, sourceFragment, withBom } from './csv';
export type { CsvDocument, CsvField, CsvRecord } from './csv';
export { detectFieldReasons } from './classify';
export {
  FIELD_SPECS,
  CATEGORY_META,
  FIELD_FORMAT_VERSION,
  AUDIT_CAP,
  resolveFieldKey,
  fieldLabel,
} from './spec';
export { processCsv, processDocument, summarizeTimings, auditPage } from './process';
export type {
  BatchResult,
  RecordResult,
  FieldResult,
  Reason,
  CategoryCode,
  AuditEntry,
  TimingStats,
  RowVerdict,
  BrowserMemoryInfo,
} from './types';
