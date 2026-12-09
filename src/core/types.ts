export type CarrierId = 'note-editor' | 'description-attribute' | 'announcement-preview';
export type Verdict = 'accept' | 'reject';
export type LinkKind = 'internal' | 'external' | 'unsafe' | 'data-image';

export const CARRIER_IDS: readonly CarrierId[] = [
  'note-editor',
  'description-attribute',
  'announcement-preview',
] as const;

export const CARRIER_LABELS: Record<CarrierId, string> = {
  'note-editor': '备注编辑区',
  'description-attribute': '说明属性承载位置',
  'announcement-preview': '对外公告预览位置',
};

export interface SourceAttribution {
  declared: boolean;
  systemId?: string;
  label: string;
  channel?: string;
}

export interface Representation {
  id: string;
  mimeType: string;
  kind: 'text' | 'html' | 'bitmap';
  content?: string;
  baseUri?: string;
  fileName?: string;
  localPath?: string;
  mediaType?: string;
  width?: number;
  height?: number;
  sizeBytes?: number;
  source?: SourceAttribution;
  note?: string;
}

export interface ClipboardPackage {
  packageId: string;
  workOrderId?: string;
  receivedAt: string;
  source: SourceAttribution;
  representations: Representation[];
  resourceMirror?: Record<string, string>;
  tags?: string[];
  title?: string;
}

export interface BatchFile {
  batchId: string;
  shift: string;
  operator: string;
  generatedAt: string;
  siteOrigin: string;
  platformPriority: string[];
  assetRoot?: string;
  scaleFactor?: number;
  packages: ClipboardPackage[];
}

export interface LinkDecision {
  repId: string;
  tag: 'a' | 'img' | 'text-url';
  raw: string;
  normalized: string;
  canonical: string;
  kind: LinkKind;
  embeddedExternal: string[];
  mirrorPath?: string;
  rounds: number;
}

export interface FieldExtraction {
  description: string;
  locationCode: string;
  appointmentSlot: string;
  allLocationCodes: string[];
  allSlots: string[];
  allDescriptions: string[];
}

export interface RepresentationInterpretation {
  repId: string;
  mimeType: string;
  kind: Representation['kind'];
  rank: number;
  usable: boolean;
  degradeReason?: string;
  text: string;
  textLength: number;
  fields: FieldExtraction;
  links: LinkDecision[];
  images: LinkDecision[];
  maxNestingDepth: number;
}

export interface ContradictionItem {
  repId: string;
  value: string;
}

export interface CrossContradiction {
  field: 'locationCode' | 'appointmentSlot' | 'description';
  items: ContradictionItem[];
  chosenRepId: string;
  resolvedValue: string;
}

export interface OffendingEntry {
  type: 'undeclared-source' | 'unsafe-link-scheme' | 'external-destination' | 'internal-field-conflict' | 'content-too-short' | 'empty-selected';
  value: string;
  repId: string;
  carrier?: CarrierId;
}

export interface RejectLanding {
  representationId: string;
  mimeType: string;
  primaryCarrier: CarrierId;
  carriers: CarrierId[];
  reasons: string[];
  offending: OffendingEntry[];
}

export interface PackageDecision {
  packageId: string;
  workOrderId: string;
  receivedAt: string;
  verdict: Verdict;
  selectedRepresentationId: string | null;
  selectedMimeType: string | null;
  selectedKind: Representation['kind'] | null;
  sourceDeclared: boolean;
  sourceSystemId: string;
  sourceLabel: string;
  interpretations: RepresentationInterpretation[];
  visibleText: string;
  fields: FieldExtraction;
  links: LinkDecision[];
  images: LinkDecision[];
  carrierText: Record<CarrierId, string>;
  carrierLinks: Record<CarrierId, LinkDecision[]>;
  contradictions: CrossContradiction[];
  landing: RejectLanding | null;
  reasons: string[];
  adjudicationMs: number;
  ruleVersion: string;
  contentHash: string;
}

export interface AuditRecord {
  auditId: string;
  runId: string;
  batchId: string;
  shift: string;
  operator: string;
  recordedAt: string;
  packageId: string;
  workOrderId: string;
  verdict: Verdict;
  acceptedRepresentationId: string | null;
  acceptedMimeType: string | null;
  selectedKind: Representation['kind'] | null;
  sourceDeclared: boolean;
  sourceSystemId: string;
  sourceLabel: string;
  description: string;
  locationCode: string;
  appointmentSlot: string;
  linkDestinations: string[];
  imageDestinations: string[];
  contradictionCount: number;
  rejectLanding: RejectLanding | null;
  contentHash: string;
  ruleVersion: string;
}

export interface BlockedEntrySummary {
  packageId: string;
  workOrderId: string;
  representationId: string | null;
  mimeType: string | null;
  primaryCarrier: CarrierId | null;
  carriers: CarrierId[];
  reasons: string[];
  summary: string;
}

export interface ExitConclusion {
  exitId: 'note-delivery' | 'announcement-sync';
  title: string;
  go: boolean;
  total: number;
  accepted: number;
  blocked: number;
  releasedPackageIds: string[];
  blockedEntries: BlockedEntrySummary[];
  statement: string;
}

export interface AdjudicationSample {
  packageId: string;
  ms: number;
}

export interface BatchRunResult {
  batchId: string;
  ruleVersion: string;
  decisions: PackageDecision[];
  samples: AdjudicationSample[];
  p95Ms: number;
  maxMs: number;
  startedAt: string;
}
