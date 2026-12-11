export type Decision = 'release' | 'rewrite' | 'reject';

export type IssueCategory =
  | 'hidden-focus-order'
  | 'external-reference'
  | 'embedded-vector'
  | 'entity-stack';

export type ScopeState = 'preview' | 'active';

export type ScopeMode = 'suppressed' | 'effective' | 'rejected';

export interface FragmentInput {
  id: string;
  fixtureId: string;
  sceneNo: string;
  source: string;
  morphology?: string;
  occurrence?: number;
  duplicateOf?: string;
  legal?: boolean;
}

export interface SourceLocation {
  start: number;
  end: number;
  line: number;
  column: number;
  field: string;
  token: string;
}

export interface AdjudicationIssue {
  category: IssueCategory;
  code: string;
  message: string;
  evidence: string;
  location: SourceLocation;
  hint: string;
}

export interface ScopeConclusion {
  state: ScopeState;
  mode: ScopeMode;
  inert: boolean;
  focusOrder: string[];
  hitTargets: string[];
  tooltips: string[];
  note: string;
}

export interface FragmentResult {
  id: string;
  fixtureId: string;
  sceneNo: string;
  occurrence: number;
  duplicateOf: string | null;
  legal: boolean;
  charCount: number;
  morphology: string;
  decision: Decision;
  category: IssueCategory | null;
  issues: AdjudicationIssue[];
  sanitizedHtml: string;
  focusOrder: string[];
  hitTargets: string[];
  tooltips: string[];
  preview: ScopeConclusion;
  active: ScopeConclusion;
  elapsedMs: number;
  sourceHash: string;
}

export interface BatchSummary {
  total: number;
  release: number;
  rewrite: number;
  reject: number;
  legal: number;
  legalRejected: number;
  categoryCounts: Record<IssueCategory, number>;
  distinctIds: number;
  duplicateOccurrences: number;
}

export interface BatchResult {
  profile: string;
  results: FragmentResult[];
  byId: Map<string, FragmentResult>;
  byFixtureId: Map<string, FragmentResult>;
  summary: BatchSummary;
  p50Ms: number;
  p95Ms: number;
  maxMs: number;
  signature: string;
}

export interface TimingStats {
  count: number;
  p50Ms: number;
  p95Ms: number;
  maxMs: number;
  meanMs: number;
}

export interface OracleScope {
  mode: ScopeMode;
  focusOrder: string[];
  hitTargets: string[];
  tooltips: string[];
  note?: string;
}

export interface OracleFragment {
  id: string;
  fixtureId: string;
  sceneNo: string;
  legal: boolean;
  expectDecision: Decision;
  expectCategory: IssueCategory | null;
  expectPreview: OracleScope;
  expectActive: OracleScope;
}

export interface OracleFile {
  format: string;
  profile: string;
  total: number;
  summary: {
    legal: number;
    release: number;
    rewrite: number;
    reject: number;
    byCategory: Record<IssueCategory, number>;
  };
  fragments: OracleFragment[];
}

export interface RuntimeCorpusFile {
  format: string;
  profile: string;
  count: number;
  fragments: FragmentInput[];
}

export interface SanitizedModel {
  html: string;
  focusOrder: string[];
  hitTargets: string[];
  tooltips: string[];
  hasHiddenInteractive: boolean;
  hasUnsafeVector: boolean;
}

export interface SanitizeOptions {
  stripHiddenInteractions?: boolean;
  stripUnsafeVectors?: boolean;
  origin?: string;
}

export const CATEGORY_META: Record<
  IssueCategory,
  { label: string; hint: string }
> = {
  'hidden-focus-order': {
    label: '焦点顺序落到隐藏元素',
    hint: '移除隐藏容器内的 tabindex、链接或控件标记，只保留可见说明文字后重提该条。',
  },
  'external-reference': {
    label: '残留外部引用',
    hint: '删除站外主机、脚本、事件属性或危险协议引用，灯位链接只使用站内 /lights/ 路径。',
  },
  'embedded-vector': {
    label: '内嵌矢量内容承载不当',
    hint: '矢量图内不得使用 foreignObject、外部 use/image 或脚本；仅保留本地安全 SVG 图元。',
  },
  'entity-stack': {
    label: '实体编码多层叠加',
    hint: '只保留单层可见字符实体，不得用 &amp;lt; 等形式叠加还原出标签或可执行属性。',
  },
};
