export type Scale = 'base' | 'triple';

export type Carrier = 'body' | 'formula' | 'figure' | 'legend' | 'inline';

export type Verdict = 'public' | 'rewrite' | 'reject';

export type IssueCategory =
  | 'math-nested-markup'
  | 'foreign-namespace-element'
  | 'event-attribute'
  | 'link-writing';

export type BoundaryKind =
  | 'empty'
  | 'single-text'
  | 'repeated-paragraph'
  | 'long-formula'
  | 'mixed-prose-formula'
  | 'formula-only'
  | 'figure-marker'
  | 'inline-supplement'
  | 'suspicious';

export interface SourceParts {
  body?: string;
  math?: string;
  inlineMarkup?: string;
  foreignGraphic?: string;
  styleDeclaration?: string;
  figureLink?: string;
}

export interface CaptionFragment {
  id: string;
  batch: Scale;
  ordinal: number;
  carrier: Carrier;
  partner: string;
  figureNo: string;
  kind: BoundaryKind;
  text: string;
  parts?: SourceParts;
  expected?: FragmentExpectation;
}

export interface IssueLocation {
  path: string;
  line: number;
  column: number;
  offsetStart: number;
  offsetEnd: number;
  token: string;
}

export interface AdjudicationIssue {
  code: string;
  category: IssueCategory;
  severity: 'rewrite' | 'reject';
  message: string;
  suggestion: string;
  location: IssueLocation;
  evidence: string;
}

export type SerializedNode =
  | { nodeType: 'text'; text: string }
  | {
      nodeType: 'element';
      tag: string;
      namespace: string;
      attrs: Record<string, string>;
      children: SerializedNode[];
    };

export interface FormulaShape {
  tag: string;
  text?: string;
  children?: FormulaShape[];
}

export interface FormulaExpectation {
  mathIndex: number;
  display: boolean;
  visibleText: string;
  shape: FormulaShape;
  fractionCount: number;
  superscriptCount: number;
  subscriptCount: number;
  outsideTrailingText: string[];
}

export interface OwnershipExpectation {
  mathCount: number;
  svgCount: number;
  htmlParagraphCount: number;
  outsideMathTexts: string[];
  forbiddenTags: string[];
  forbiddenAttributes: string[];
  externalUrls: string[];
}

export interface FragmentExpectation {
  verdict: Verdict;
  categories: IssueCategory[];
  issueCodes?: string[];
  formula?: FormulaExpectation[];
  ownership: OwnershipExpectation;
  countsFormulaFidelity: boolean;
  duplicateGroup?: string;
}

export interface MathRootInfo {
  id: string;
  index: number;
  display: boolean;
  namespace: 'http://www.w3.org/1998/Math/MathML';
  start: number;
  end: number;
  delimiter: string;
  shape: FormulaShape;
  visibleText: string;
  fractionCount: number;
  superscriptCount: number;
  subscriptCount: number;
}

export interface SvgRootInfo {
  id: string;
  index: number;
  namespace: 'http://www.w3.org/2000/svg';
  shape: string;
  label: string;
  start: number;
  end: number;
}

export interface CaptionDocument {
  root: SerializedNode;
  mathRoots: MathRootInfo[];
  svgRoots: SvgRootInfo[];
  paragraphCount: number;
  textLength: number;
}

export interface AdjudicationResult {
  id: string;
  verdict: Verdict;
  issues: AdjudicationIssue[];
  document: CaptionDocument;
  fingerprint: string;
  adjudicatedAtMs?: number;
}

export interface CorpusFile {
  profile: Scale;
  generatedAt: string;
  baselineCommit: string;
  recordId: string;
  count: number;
  fragments: CaptionFragment[];
}

export interface OracleEntry {
  id: string;
  batch: Scale;
  carrier: Carrier;
  kind: BoundaryKind;
  verdict: Verdict;
  expected: FragmentExpectation;
  result: {
    verdict: Verdict;
    issues: AdjudicationIssue[];
    document: CaptionDocument;
    fingerprint: string;
  };
}

export interface OracleFile {
  profile: Scale;
  generatedAt: string;
  count: number;
  entries: OracleEntry[];
}

export interface BatchAdjudicationReport {
  profile: Scale;
  total: number;
  counts: Record<Verdict, number>;
  categoryCounts: Record<IssueCategory, number>;
  issueCount: number;
  ownershipMismatches: number;
  verdictMismatches: number;
  untraceableIssues: number;
  orderFlips: number;
  carrierFlips: number;
  formulaFidelity: {
    denominator: number;
    matched: number;
    ratio: number;
  };
  p95Ms: number;
  maxMs: number;
  fingerprint: string;
  entries: Array<{
    id: string;
    verdict: Verdict;
    issueCount: number;
    categories: IssueCategory[];
    fingerprint: string;
  }>;
}
