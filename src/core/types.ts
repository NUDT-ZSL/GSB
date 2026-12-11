export type AttackClass =
  | 'attribute-injection'
  | 'protocol-variant'
  | 'escaped-insertion'
  | 'nested-reference';

export type CategoryKey =
  | 'attr-quote-breakout'
  | 'attr-event-handler'
  | 'attr-tag-embed'
  | 'proto-js-scheme'
  | 'proto-obfuscated-scheme'
  | 'proto-unauthorized-host'
  | 'proto-nonauthorized-local'
  | 'escape-entity'
  | 'escape-unicode'
  | 'escape-percent'
  | 'nested-marker-in-field'
  | 'nested-url-in-param'
  | 'nested-deep-reference';

export type MarkKind = 'emphasis' | 'sfx' | 'frame' | 'arrow' | 'ref';

export interface Authority {
  origin: string;
  allowedOrigins: string[];
  allowedHostnames: string[];
}

export type InlineNode =
  | { type: 'text'; text: string }
  | { type: 'emphasis'; children: InlineNode[] }
  | { type: 'sfx'; children: InlineNode[] }
  | { type: 'frame'; depth: number; children: InlineNode[] }
  | { type: 'arrow'; page: string }
  | { type: 'ref'; refId: string; src: string; alt: string };

export interface RefLanding {
  url: string;
  alt: string;
}

export interface MarkCounts {
  emphasis: number;
  sfx: number;
  frame: number;
  arrow: number;
  ref: number;
}

export interface CategoryDef {
  key: CategoryKey;
  cls: AttackClass;
  label: string;
  reason: string;
  fixHint: string;
}

export interface Verdict {
  id: string;
  decision: 'accept' | 'block';
  visibleText?: string;
  refs?: RefLanding[];
  marks?: MarkCounts;
  categoryKey?: CategoryKey;
  attackClass?: AttackClass;
  categoryLabel?: string;
  reason?: string;
  evidence?: string;
  fixHint?: string;
  parseMs?: number;
}

export interface CategoryRow {
  key: CategoryKey;
  cls: AttackClass;
  label: string;
  reason: string;
  fixHint: string;
  count: number;
  fragmentIds: string[];
}

export interface MergeReport {
  datasetId: string;
  total: number;
  accepted: number;
  blocked: number;
  verdicts: Record<string, Verdict>;
  categories: CategoryRow[];
  categoryByFragment: Record<string, CategoryKey>;
  editorialVerdict: 'PRINT_READY' | 'RETURN_TO_ARTIST';
  coreMergeMs: number;
}

export interface CorpusExpectation {
  decision: 'accept' | 'block';
  visibleText?: string;
  refs?: RefLanding[];
}

export interface CorpusFragment {
  id: string;
  index: number;
  dataset: string;
  raw: string;
  form?: 'plain' | 'nested-frame' | 'escaped-entity' | 'escaped-unicode';
  equivGroup?: string;
  kind: 'legal' | 'attack';
  attackClass?: AttackClass;
  categoryKey?: CategoryKey;
  expect: CorpusExpectation;
}

export interface CorpusDataset {
  id: string;
  label: string;
  scale: 'base' | 'stress' | 'ext' | 'equiv';
  maxChars: number;
  fragments: CorpusFragment[];
}
