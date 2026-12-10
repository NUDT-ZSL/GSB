export type FragmentForm =
  | 'full-table'
  | 'single-cell'
  | 'row'
  | 'empty-row'
  | 'header-group'
  | 'footnote'
  | 'duplicate'
  | 'mutation';

export type Verdict = 'accept' | 'reject';

export type AttributionRole =
  | 'table'
  | 'header'
  | 'generation'
  | 'name'
  | 'branch'
  | 'note'
  | 'footnote'
  | 'separator'
  | 'cell';

export interface FragmentInput {
  id: string;
  lineageId: string;
  ancestorBranch: string;
  form: FragmentForm;
  html: string;
  submissionIndex?: number;
  sourceBatch?: string;
}

export interface FragmentBatch {
  schema: 'genealogy-fragment-batch-v1';
  batchId: string;
  seed: number;
  scale: 1 | 3;
  generatedAt: string;
  fragments: FragmentInput[];
}

export interface SourceRange {
  byteStart: number;
  byteEnd: number;
  charStart?: number;
  charEnd?: number;
}

export interface ReviewIssue {
  code: string;
  category:
    | 'unsafe-structure'
    | 'attribute-boundary'
    | 'nested-structure'
    | 'dangerous-link'
    | 'malformed-markup'
    | 'identity'
    | 'grid-consistency'
    | 'unadjudicable';
  message: string;
  path: string;
  range: SourceRange;
  excerpt?: string;
  severity: 'block' | 'warn';
}

export interface AttributionItem {
  ordinal: number;
  kind: 'text' | 'link';
  text: string;
  href?: string;
  rowIndex: number;
  rowSegment: string;
  rowLabel?: string;
  cellOrdinal: number;
  cellPath: string;
  gridRow: number;
  gridCol: number;
  rowspan: number;
  colspan: number;
  role: AttributionRole;
  ownerKey: string;
}

export interface ReferenceRow {
  section: 'thead' | 'tbody' | 'tfoot';
  rowIndex: number;
  rowSegment: string;
  rowLabel?: string;
  domPath: string;
  cells: ReferenceCell[];
}

export interface ReferenceCell {
  cellOrdinal: number;
  tag: 'td' | 'th';
  cellPath: string;
  gridRow: number;
  gridCol: number;
  rowspan: number;
  colspan: number;
  role: AttributionRole;
  text: string;
  links: Array<{ text: string; href: string }>;
}

export interface FragmentReference {
  fragmentId: string;
  lineageId: string;
  ancestorBranch: string;
  form: FragmentForm;
  expectedVerdict: Verdict;
  tablePath: string;
  rows: ReferenceRow[];
  items: AttributionItem[];
  visibleTextUnion: string[];
  linkTargets: string[];
  plantedCategories?: string[];
}

export interface ReferenceFile {
  schema: 'genealogy-structure-reference-v1';
  batchId: string;
  seed: number;
  scale: 1 | 3;
  generatedAt: string;
  fragments: FragmentReference[];
}

export interface PlantedIssueSeed {
  category: string;
  code: string;
  path: string;
  keyword?: string;
}

export interface CorpusManifest {
  schema: 'genealogy-corpus-manifest-v1';
  batchId: string;
  seed: number;
  scale: 1 | 3;
  totals: { total: number; legal: number; mutation: number; duplicateGroups: number };
  fragments: Array<{
    id: string;
    lineageId: string;
    ancestorBranch: string;
    form: FragmentForm;
    expectedVerdict: Verdict;
    categories: string[];
    plantedIssues?: PlantedIssueSeed[];
    duplicateGroup?: string;
    representativeOf?: string;
  }>;
}

export interface ParsedCell {
  tag: 'td' | 'th';
  attrs: Map<string, string>;
  attrRanges: Map<string, SourceRange>;
  range: SourceRange;
  children: ParseNode[];
  cellOrdinal: number;
  rowIndex: number;
  section: 'thead' | 'tbody' | 'tfoot';
  rowSegment: string;
  rowLabel?: string;
  domPath: string;
  gridRow: number;
  gridCol: number;
  rowspan: number;
  colspan: number;
  role: AttributionRole;
  text: string;
}

export interface ParsedRow {
  section: 'thead' | 'tbody' | 'tfoot';
  rowIndex: number;
  rowSegment: string;
  rowLabel?: string;
  domPath: string;
  cells: ParsedCell[];
  range: SourceRange;
}

export interface ParsedTable {
  root: ElementNode;
  table: ElementNode;
  rows: ParsedRow[];
  items: AttributionItem[];
  links: AttributionItem[];
  textByOwner: Map<string, string[]>;
  canonicalHtml: string;
  syntheticWrapper: boolean;
}

export interface ParseResult {
  root: ElementNode;
  nodes: ParseNode[];
  comments: CommentNode[];
  tables: ElementNode[];
  tokenizerIssues: ReviewIssue[];
  parseIssues: ReviewIssue[];
  table?: ParsedTable;
}

export interface ElementNode {
  type: 'element';
  tag: string;
  attrs: Map<string, string>;
  attrRanges: Map<string, SourceRange>;
  range: SourceRange;
  children: ParseNode[];
  parent?: ElementNode;
  selfClosing?: boolean;
  implicit?: boolean;
}

export interface TextNode {
  type: 'text';
  value: string;
  range: SourceRange;
}

export interface CommentNode {
  type: 'comment';
  value: string;
  range: SourceRange;
}

export type ParseNode = ElementNode | TextNode | CommentNode;

export interface FragmentAnalysis {
  input: FragmentInput;
  byteLength: number;
  parse?: ParseResult;
  issues: ReviewIssue[];
  verdict: Verdict;
  categories: string[];
  attribution: FragmentReference;
  canonicalHtml: string;
  roleSummary: Array<{ role: AttributionRole; text: string; cellPath: string }>;
}

export interface MergedTextEntry {
  text: string;
  kind: 'text' | 'link';
  href?: string;
  ownerKey: string;
  cellPath: string;
  rowSegment: string;
  role: AttributionRole;
  sourceFragmentIds: string[];
  occurrenceCount: number;
}

export interface MergedLineage {
  lineageId: string;
  ancestorBranch: string;
  sourceFragmentIds: string[];
  duplicateGroup?: string;
  mergedHtml: string;
  uniqueEntries: MergedTextEntry[];
  uniqueTextCount: number;
  duplicateRemovedCount: number;
  pathAnnotations: string[];
}

export interface BatchResult {
  batchId: string;
  seed: number;
  scale: 1 | 3;
  total: number;
  acceptedCount: number;
  rejectedCount: number;
  analyses: FragmentAnalysis[];
  accepted: FragmentAnalysis[];
  rejected: FragmentAnalysis[];
  mergedLineages: MergedLineage[];
  duplicateGroups: Array<{
    lineageId: string;
    groupId: string;
    sourceFragmentIds: string[];
    unionTextCount: number;
    mergedTextCount: number;
    duplicateOccurrencesRemoved: number;
  }>;
  countsByCategory: Record<string, number>;
  processedAt: string;
}

export interface FailureSummaryEntry {
  fragmentId: string;
  lineageId?: string;
  byteStart: number;
  byteEnd: number;
  category: string;
  path: string;
  reason: string;
}

export interface BatchFailureDigest {
  status: 'failed';
  batchId?: string;
  totalEntries: number;
  truncated: boolean;
  summaryBytes: number;
  entries: FailureSummaryEntry[];
}
