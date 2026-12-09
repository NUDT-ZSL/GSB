export type HeadingLevel = 1 | 2 | 3;

export interface HeadingBlock {
  type: "heading";
  id: string;
  level: HeadingLevel;
  text: string;
}

export interface ParagraphBlock {
  type: "paragraph";
  id: string;
  text: string;
}

export interface ImageBlock {
  type: "image";
  id: string;
  alt: string;
  caption: string;
  color: string;
}

export interface ListItem {
  id: string;
  text: string;
  children?: ListItem[];
}

export interface ListBlock {
  type: "list";
  id: string;
  ordered: boolean;
  items: ListItem[];
}

export interface ControlBlock {
  type: "control";
  id: string;
  label: string;
  description: string;
  appearance: "button" | "checkbox";
  pressed?: boolean;
}

export type ContentBlock =
  | HeadingBlock
  | ParagraphBlock
  | ImageBlock
  | ListBlock
  | ControlBlock;

export interface LinkDeclaration {
  id: string;
  label: string;
  kind: "internal" | "external";
  href: string;
  targetId?: string;
}

export interface Manuscript {
  id: string;
  title: string;
  summary: string;
  blocks: ContentBlock[];
  links: LinkDeclaration[];
  hostileMarkers?: string[];
}

export const REASON_CATEGORIES = [
  "a11y-name",
  "structure",
  "link-target",
  "adversarial",
  "artifact-leak",
] as const;

export type ReasonCategory = (typeof REASON_CATEGORIES)[number];

export interface DecisionFinding {
  category: ReasonCategory;
  code: string;
  detail: string;
  evidence?: string;
}

export interface ManuscriptDecision {
  manuscriptId: string;
  contentDigest: string;
  disposition: "publish" | "return";
  findings: DecisionFinding[];
  findingsTruncated: number;
  publicationId: string;
  publicationPath: string;
}

export interface ViewportProfile {
  id: string;
  label: string;
  width: number;
  height: number;
}

export interface BandwidthProfile {
  id: string;
  label: string;
  latencyMs: number;
  downloadKbps: number;
  uploadKbps: number;
}

export interface ProbeConfig {
  id: string;
  viewport: ViewportProfile;
  bandwidth: BandwidthProfile;
}

export interface AxNodeEvidence {
  role: string;
  name: string;
  level?: number;
  depth: number;
}

export interface SessionEvidence {
  configId: string;
  viewport: ViewportProfile["id"];
  bandwidth: BandwidthProfile["id"];
  manuscriptId: string;
  pageSha256: string;
  provenanceMatched: boolean;
  a11yNames: Array<{ kind: "image" | "control"; expected: string; actual: string }>;
  headings: Array<{ name: string; level: number }>;
  listOutline: string;
  expectedListOutline: string;
  internalLinks: Array<{
    targetId: string;
    hashAfterClick: string;
    targetVisible: boolean;
    matched: boolean;
  }>;
  externalLinks: Array<{ expected: string; actual: string; matched: boolean }>;
  scriptElements: number;
  inlineEventAttributes: number;
  javascriptUrls: number;
  cspScriptRestricted: boolean;
  scriptExecutionEventCount: number;
  externalRequestCount: number;
  sameOriginRequestCount: number;
  pageLoadMs: number;
  passed: boolean;
}

export interface AuditArchive {
  schemaVersion: "1";
  buildId: string;
  sourceDigest: string;
  generatedAt: string;
  servedFrom: "dist";
  manifestSha256: string;
  sessions: SessionEvidence[];
  archiveBudget: {
    maxRuns: number;
    maxBytes: number;
  };
}

export interface BatchVerdict {
  decision: "publish" | "return";
  publishedCount: number;
  returnedCount: number;
  compliantReturned: number;
  falseReturnRate: number;
  decisions: ManuscriptDecision[];
  decisionDigest: string;
  recordCap: {
    maxDecisions: number;
    maxFindingsPerDecision: number;
    totalFindings: number;
    capReached: boolean;
  };
}

export interface AuditReport extends BatchVerdict {
  buildId: string;
  sourceDigest: string;
  runMetadata: {
    generatedAt: string;
    auditWallMs: number;
    baselineWallMs: number;
    wallRatio: number;
    peakBrowserRssMiB: number;
    maxBrowserRssMiB: number;
    archivePath: string;
    archiveBytes: number;
    newlyPublishedCount: number;
    duplicateSuppressedCount: number;
  };
  probeConfigs: ProbeConfig[];
  sessions: SessionEvidence[];
  artifactAudit: {
    debugMapCount: number;
    sourcePathLeakCount: number;
    sourceMappingUrlCount: number;
    manifestHashMatched: boolean;
    pagesMatched: boolean;
  };
}
