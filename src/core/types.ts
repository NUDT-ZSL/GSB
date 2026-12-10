export type RowVerdict = 'pass' | 'quarantine';

export type CategoryCode =
  | 'control-character'
  | 'markup-structure'
  | 'event-handler'
  | 'script-protocol'
  | 'template-marker';

export interface Reason {
  category: CategoryCode;
  field: string;
  message: string;
  evidence: string;
}

export interface FieldResult {
  field: string;
  key: string;
  value: string;
  verdict: RowVerdict;
  reasons: Reason[];
  tokenStart: number;
  tokenEnd: number;
}

export interface RecordResult {
  index: number;
  recordNo: string;
  recordLine: number;
  headers: string[];
  cells: Record<string, string>;
  fields: FieldResult[];
  rowVerdict: RowVerdict;
  reasons: Reason[];
  elapsedMs: number;
}

export interface TimingStats {
  count: number;
  totalMs: number;
  meanMs: number;
  p50Ms: number;
  p95Ms: number;
  p99Ms: number;
  maxMs: number;
  minMs: number;
}

export interface AuditEntry {
  cursor: number;
  index: number;
  recordNo: string;
  field: string;
  category: CategoryCode;
  message: string;
  evidence: string;
}

export interface BatchResult {
  sourceName: string;
  textLength: number;
  headers: string[];
  records: RecordResult[];
  timing: TimingStats;
  passCount: number;
  quarantineCount: number;
  fieldViolationCount: number;
  categoryCounts: Partial<Record<CategoryCode, number>>;
  auditEntries: AuditEntry[];
  auditAll: AuditEntry[];
  auditTotal: number;
  auditCap: number;
}

export interface BrowserMemoryInfo {
  usedJSHeapSize?: number;
  totalJSHeapSize?: number;
  jsHeapLimit?: number;
}
