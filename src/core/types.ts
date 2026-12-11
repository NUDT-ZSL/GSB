export const ENGINE_VERSION = '1.0.0';

export type DecisionStatus = 'effective' | 'ineffective';

export type FailureCode =
  | 'property-name-escape'
  | 'unit-out-of-range'
  | 'duplicate-covered'
  | 'var-fallback-missing'
  | 'empty-value'
  | 'invalid-value'
  | 'unknown-property'
  | 'syntax-error';

export const REASON_LABELS_ZH: Record<FailureCode, string> = {
  'property-name-escape': '属性名转义无法归并',
  'unit-out-of-range': '单位越界或非法单位',
  'duplicate-covered': '被同类重复声明覆盖',
  'var-fallback-missing': '变量回退缺失',
  'empty-value': '声明取值为空',
  'invalid-value': '非法取值无法解析',
  'unknown-property': '未登记的注记属性',
  'syntax-error': '声明语法残缺',
};

export interface Position {
  line: number;
  column: number;
  offset: number;
  endOffset: number;
}

export interface DeclarationEntryInput {
  id?: string;
  selector: string;
  text: string;
  line?: number;
  column?: number;
  offset?: number;
  endOffset?: number;
  order?: number;
}

export interface StyleBatchFile {
  schema: 'map-label-style-batch-v1';
  batchId: string;
  sheetId: string;
  version: string;
  title: string;
  sourceFile?: string;
  sourceSha256?: string;
  baseFontSizePx?: number;
  entries: DeclarationEntryInput[];
}

export interface ReferenceExpansion {
  name: string;
  value: string;
}

export interface ReferenceRecord {
  id: string;
  selector: string;
  name: string;
  value: string | null;
  status: DecisionStatus;
  reasonCode: FailureCode | null;
  expansions?: ReferenceExpansion[];
  traceVariables?: string[];
  traceSourceIds?: string[];
  coveredBy?: string | null;
}

export interface StyleReferenceFile {
  schema: 'map-label-style-reference-v1';
  batchId: string;
  sheetId: string;
  version: string;
  title: string;
  records: ReferenceRecord[];
}

export interface TraceStep {
  kind: 'custom-property' | 'fallback' | 'shorthand-subproperty' | 'literal';
  name: string;
  sourceDeclarationId: string | null;
  value: string;
  viaFallback?: boolean;
}

export interface Expansion {
  name: string;
  value: string;
  sourceDeclarationId: string;
  won: boolean;
}

export interface ResolutionTrace {
  raw: string;
  resolved: string;
  steps: TraceStep[];
}

export interface CascadeInfo {
  groupKey: string;
  role: 'winner' | 'covered' | 'alone';
  winnerId: string | null;
  coverKind: 'exact-repeat' | 'shorthand-expansion' | null;
}

export interface Decision {
  id: string;
  index: number;
  selector: string;
  position: Position;
  rawText: string;
  rawName: string;
  rawValue: string;
  name: string;
  nameEscaped: boolean;
  nameMalformed: boolean;
  isCustomProperty: boolean;
  normalizedValue: string | null;
  status: DecisionStatus;
  reasonCode: FailureCode | null;
  reasonLabel: string | null;
  reasonDetail: string | null;
  expansions: Expansion[];
  resolution: ResolutionTrace | null;
  trace: TraceStep[];
  cascade: CascadeInfo;
  fixHint: string | null;
  referenceCoverage: 'covered' | 'uncovered';
  costWeight: number;
}

export interface CascadeBinding {
  selector: string;
  ruleIndex: number;
  longhand: string;
  declarationId: string;
  viaShorthand: boolean;
  value: string;
  order: number;
}

export type BatchVerdict = 'releasable' | 'needs-revision' | 'inconclusive';
export type DrawCostTier = 'light' | 'standard' | 'heavy';

export interface AdjudicationResult {
  schema: 'map-label-adjudication-v1';
  engineVersion: string;
  batchId: string;
  sheetId: string;
  version: string;
  title: string;
  sourceSha256?: string;
  total: number;
  effectiveCount: number;
  ineffectiveCount: number;
  reasonCounts: Partial<Record<FailureCode, number>>;
  escapedNameCount: number;
  shorthandCount: number;
  varReplacementCount: number;
  tracedCount: number;
  untraceableCount: number;
  drawCostTier: DrawCostTier;
  costScore: number;
  verdict: BatchVerdict;
  verdictReasons: string[];
  decisions: Decision[];
  cascadeBindings: CascadeBinding[];
  generatedAt: string;
}

export interface ReferenceMismatch {
  id: string;
  field: 'name' | 'value' | 'status' | 'reasonCode' | 'expansions' | 'trace' | 'coveredBy';
  expected: unknown;
  actual: unknown;
}

export interface ReferenceComparison {
  schema: 'map-label-reference-comparison-v1';
  batchId: string;
  totalDeclarations: number;
  referenceRecords: number;
  coveredCount: number;
  uncoveredIds: string[];
  missingReferenceIds: string[];
  mismatchCount: number;
  mismatches: ReferenceMismatch[];
  normalizationMismatchCount: number;
  statusMismatches: ReferenceMismatch[];
  reasonMismatches: ReferenceMismatch[];
  traceMismatches: ReferenceMismatch[];
  pass: boolean;
}
