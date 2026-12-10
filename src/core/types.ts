export type Verdict = 'accepted' | 'rejected';

export type IssueCode =
  | 'ATTRIBUTE_NAME'
  | 'REFERENCE_DESTINATION'
  | 'CONTENT_DEGRADATION';

export type IssueCategory = '属性名解释' | '引用去向' | '可见内容退化';

export type BlockRole = 'formula-card' | 'quiz-stem' | 'explanation' | 'paragraph';

export type LinkRole = 'question' | 'analysis' | 'source' | 'label';

export interface SourceLocation {
  field: string;
  path?: string;
  blockIndex?: number;
  start: number;
  end: number;
  line: number;
  column: number;
  token?: string;
}

export interface AuditIssue {
  code: IssueCode;
  category: IssueCategory;
  message: string;
  providerHint: string;
  evidence: string;
  location: SourceLocation;
}

export interface TextBlockInput {
  id: string;
  role: BlockRole;
  text: string;
}

export interface ImageBlockInput {
  id: string;
  role: 'image';
  src: string;
  alt: string;
}

export type ContentBlockInput = TextBlockInput | ImageBlockInput;

export interface EntryInput {
  id: string;
  bankId: string;
  provider: string;
  questionNumber: string;
  questionUrl: string;
  analysisUrl: string;
  sourceUrl: string;
  blocks: ContentBlockInput[];
  attributes?: Record<string, unknown>;
}

export type RenderNode =
  | { kind: 'text'; value: string }
  | { kind: 'math'; children: RenderNode[] }
  | { kind: 'strong'; children: RenderNode[] }
  | { kind: 'sub'; children: RenderNode[] }
  | { kind: 'sup'; children: RenderNode[] }
  | { kind: 'fraction'; numerator: RenderNode[]; denominator: RenderNode[] }
  | { kind: 'radical'; children: RenderNode[] }
  | { kind: 'link'; role: LinkRole; href: string; children: RenderNode[] }
  | { kind: 'image'; src: string; alt: string };

export interface RenderBlock {
  id: string;
  role: BlockRole | 'image';
  nodes: RenderNode[];
}

export interface SafeEntryModel {
  id: string;
  bankId: string;
  provider: string;
  questionNumber: string;
  questionUrl: string;
  analysisUrl: string;
  sourceUrl: string;
  blocks: RenderBlock[];
}

export interface EntryAuditResult {
  id: string;
  verdict: Verdict;
  issues: AuditIssue[];
  model?: SafeEntryModel;
  auditMs: number;
  renderModelMs: number;
}

export interface BatchAuditSummary {
  total: number;
  accepted: number;
  rejected: number;
  byCode: Record<IssueCode, number>;
  legalCount: number;
  legalRejected: number;
  adversarialCount: number;
  adversarialAccepted: number;
  orderFingerprint: string;
}

export interface CorpusOracleIssue {
  code: IssueCode;
  path?: string;
  token?: string;
}

export interface CorpusOracle {
  verdict: Verdict;
  expectedCode?: IssueCode;
  legal: boolean;
  adversarial?: 'attribute' | 'reference' | 'degradation';
  issues?: CorpusOracleIssue[];
  tree?: RenderNode[];
  blockTrees?: Array<{ id: string; role: BlockRole | 'image'; tree: RenderNode[] }>;
  links?: Array<{ role: LinkRole; text: string; href: string }>;
}

export interface BankEntry extends EntryInput {
  oracle: CorpusOracle;
}

export interface CorpusFile {
  profile: '060' | '240';
  generatedAt?: string;
  seed: number;
  entries: BankEntry[];
}

export interface RuntimeCorpusFile {
  profile: '060' | '240';
  seed: number;
  entries: EntryInput[];
}
