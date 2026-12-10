export type ContextId = 'catalog' | 'schedule' | 'export';

export type IssueCategory = 'attribute' | 'element' | 'text';

export type Decision = 'public' | 'return';

export type IssueCode =
  | 'ATTRIBUTE_BREAKOUT'
  | 'EXECUTABLE_ATTRIBUTE'
  | 'DISALLOWED_ATTRIBUTE'
  | 'MALFORMED_ATTRIBUTE'
  | 'UNKNOWN_CLASS_TOKEN'
  | 'DISALLOWED_ELEMENT'
  | 'HIERARCHY_MISMATCH'
  | 'UNEXPECTED_CLOSING_TAG'
  | 'UNCLOSED_ELEMENT'
  | 'MALFORMED_TAG'
  | 'TEMPLATE_SLOT_ERROR'
  | 'TEXT_CONTEXT_MARKUP';

export interface SourcePosition {
  start: number;
  end: number;
  line: number;
  column: number;
  approximate: string;
}

export interface AdmissionIssue {
  code: IssueCode;
  category: IssueCategory;
  message: string;
  evidence: string;
  repairHint: string;
  position: SourcePosition;
}

export interface SafeTextNode {
  kind: 'text';
  value: string;
}

export interface SafeElementNode {
  kind: 'element';
  tag: string;
  attributes: Record<string, string>;
  children: SafeNode[];
}

export type SafeNode = SafeTextNode | SafeElementNode;

export interface PlaceholderOccurrence {
  key: string;
  templateStart: number;
  templateEnd: number;
  rawStart: number;
  rawEnd: number;
  slot: 'text' | 'attribute' | 'unknown';
  attributeName?: string;
  quote?: string;
}

export interface MaterializedFragment {
  id: string;
  template: string;
  values: Record<string, string>;
  raw: string;
  placeholders: PlaceholderOccurrence[];
}

export interface ContextScope {
  id: ContextId;
  label: string;
  hostSelector: string;
  slotSelector: string;
  chartContainerSelector?: string;
  originPath: string;
  insertionPath: string;
}

export interface FragmentOrigin {
  context: ContextId;
  path: string;
  order: number;
}

export interface CatalogEntry {
  id: string;
  fragmentId: string;
  targetId: string;
  targetName: string;
  ra: string;
  dec: string;
  station: string;
  instrumentStatus: 'online' | 'degraded' | 'maintenance' | 'offline' | 'unknown';
  order: number;
}

export interface FragmentRecord {
  id: string;
  kind: 'legal-reference' | 'suspicious';
  referenceKinds?: Array<'target-name' | 'coordinates' | 'superscript'>;
  station?: string;
  origin: FragmentOrigin;
  template: string;
  values: Record<string, string>;
  expectedVisibleText?: string;
  expectedDecision?: Decision;
  expectedCategories?: IssueCategory[];
}

export interface AdmissionResult {
  id: string;
  decision: Decision;
  issues: AdmissionIssue[];
  raw: string;
  safeTree?: SafeNode[];
  visibleText: string;
  boundarySignature: string;
  durationMs: number;
  placeholderCount: number;
}

export interface BatchAdmissionReport {
  profile: 'base' | 'scale' | 'custom';
  total: number;
  publicCount: number;
  returnCount: number;
  legalTotal: number;
  legalPublic: number;
  legalRejected: number;
  suspiciousTotal: number;
  suspiciousReleased: number;
  categoryCounts: Record<IssueCategory, number>;
  results: AdmissionResult[];
  durationMs: number;
}

export interface PlacementAudit {
  fragmentId: string;
  context: ContextId;
  actualPath: string;
  matchesDeclaredScope: boolean;
  differsFromOrigin: boolean;
}
