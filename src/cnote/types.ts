export type DefectCategory =
  | 'node-completed'
  | 'attribute-added'
  | 'source-link-moved'
  | 'reference-bloat';

export type Decision = 'publish' | 'return';

export interface BuildMeta {
  buildId: string;
  gitCommit: string;
  builtAt: string;
  generator: string;
  corpus: Record<string, string>;
}

export interface EditSnippet {
  id: string;
  text: string;
}

export interface LegacyRecord {
  dialect: string;
  exportedAt: string;
  payload: string;
}

export interface FragmentRecord {
  id: string;
  org: string;
  author: string;
  title: string;
  createdAt: string;
  updatedAt: string;
  tags: string[];
  body: string;
  legacy?: LegacyRecord;
}

export interface CorpusFile {
  schema: string;
  generatedAt: string;
  seed: number;
  count: number;
  edits: EditSnippet[];
  fragments: FragmentRecord[];
}

// 与 scripts/cnote-oracle.mjs 的规范树同构；attrs 为按名排序的二元组。
export type CanonNode =
  | { type: 'text'; value: string }
  | { type: 'element'; tag: string; attrs: Array<[string, string]>; children: CanonNode[] };

export interface SourcePosition {
  block: number;
  start: number;
  end: number;
}

export interface EvidenceLocation {
  kind: 'token' | 'newline' | 'attribute' | 'moved' | 'dom-path';
  block?: number;
  start?: number;
  end?: number;
  path?: string;
  attr?: string;
  value?: string;
  newlineIndex?: number;
  canonical?: SourcePosition & { label?: string };
  legacyPath?: string;
  refId?: string;
  url?: string;
}

export interface VerdictReason {
  code: string;
  category: DefectCategory;
  message: string;
  locations: EvidenceLocation[];
  measured?: Record<string, number | string | number[]>;
}

export interface CheckResult {
  id: string;
  label: string;
  ok: boolean;
  detail: string;
}

export interface FragmentVerdict {
  id: string;
  decision: Decision;
  reasons: VerdictReason[];
  checks: CheckResult[];
  metrics: {
    canonicalBytes: number;
    roundTripGrowthPct: number;
    roundTripDriftRounds: number;
    referenceStableGrowthPct: number;
    legacyGrowthPct?: number;
  };
}

export interface VerdictReport {
  corpusName: string;
  corpusSha256: string;
  total: number;
  publishCount: number;
  returnCount: number;
  verdicts: FragmentVerdict[];
}

export interface LoadedCorpus extends CorpusFile {
  sourceName: string;
  sourceUrl: string;
  sha256: string;
  editsById: Map<string, EditSnippet>;
  fragmentsById: Map<string, FragmentRecord>;
}
