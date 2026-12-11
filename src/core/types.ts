export type Scale = 'base' | 'triple';

export type Placement = 'editor' | 'entry' | 'embed';

export type Verdict = 'release' | 'rewrite' | 'reject';

export type IssueCategory =
  | 'link-protocol'
  | 'attribute-boundary'
  | 'inline-vector'
  | 'text-attribution';

export type FragmentKind =
  | 'empty'
  | 'plain'
  | 'nested'
  | 'entity'
  | 'truncated'
  | 'link'
  | 'image'
  | 'vector'
  | 'style'
  | 'mixed'
  | 'adversarial';

export interface FragmentSource {
  id: string;
  batch: Scale;
  ordinal: number;
  kind: FragmentKind;
  title: string;
  text: string;
}

export interface CorpusFile {
  profile: Scale;
  generatedAt: string;
  baselineCommit: string;
  recordId: string;
  count: number;
  fragments: FragmentSource[];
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

export type SanitizedNode =
  | {
      type: 'text';
      text: string;
      sourceStart: number;
      sourceEnd: number;
    }
  | {
      type: 'element';
      tag: string;
      namespace: string;
      attrs: Record<string, string>;
      children: SanitizedNode[];
      sourceStart: number;
      sourceEnd: number;
    };

export interface PlacementResult {
  placement: Placement;
  applicable: boolean;
  reason: string;
  root: SanitizedNode;
  visibleText: string;
  imageAlts: string[];
  linkTargets: string[];
  maxDepth: number;
  depthLimit: number;
  flattened: boolean;
}

export interface FragmentExpectation {
  verdict: Verdict;
  categories: IssueCategory[];
  editor: PlacementExpectation;
  entry: PlacementExpectation;
  embed: PlacementExpectation;
}

export interface PlacementExpectation {
  applicable: boolean;
  visibleText: string;
  imageAlts: string[];
  linkTargets: string[];
}

export interface AdjudicationResult {
  id: string;
  verdict: Verdict;
  issues: AdjudicationIssue[];
  canonical: PlacementResult;
  placements: Record<Placement, PlacementResult>;
  maxDepth: number;
  fingerprint: string;
}

export interface OracleEntry {
  id: string;
  batch: Scale;
  kind: FragmentKind;
  expected: FragmentExpectation;
  result: AdjudicationResult;
}

export interface OracleFile {
  profile: Scale;
  generatedAt: string;
  count: number;
  entries: OracleEntry[];
}

export interface BatchSummary {
  total: number;
  counts: Record<Verdict, number>;
  categoryCounts: Record<IssueCategory, number>;
  returned: number;
  releasePlusReturned: number;
  untraceableIssues: number;
  placementMismatches: number;
  verdictMismatches: number;
  textMismatches: number;
  altMismatches: number;
  linkMismatches: number;
  applicableMismatches: number;
}

export interface ProfileReport extends BatchSummary {
  profile: Scale;
  p95Ms: number;
  maxMs: number;
  orderFlips: number;
  depthFlips: number;
  fingerprint: string;
}
