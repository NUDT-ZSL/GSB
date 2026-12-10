export type ResourceKind =
  | 'glyph-volume'
  | 'weight-file'
  | 'coverage-list'
  | 'demo-page'
  | 'other';

export type ConflictClassification =
  | 'digest-collision'
  | 'cross-generation-dependency';

export type MappingStatus = 'mapped' | 'pending-adjudication';
export type ConflictStatus = 'none' | 'resolved' | 'needs-review';

export type GenerationRef = number | string | GenerationSpecInput;

export interface GenerationSpecInput {
  index?: number;
  id?: string;
  label?: string;
  name?: string;
  version?: number | string;
}

export interface GenerationSpec {
  index: number;
  id: string;
  label: string;
}

export interface CodepointRange {
  start: number;
  end: number;
  count?: number;
  block?: string;
}

export interface DependencyInput {
  id: string;
  generation?: GenerationRef;
  generationIndex?: number;
  lineageId?: string;
  requiredGeneration?: GenerationRef;
  optional?: boolean;
  reason?: string;
}

export type DependencyRef = string | DependencyInput;

export interface ResourceInput {
  id: string;
  resourceId?: string;
  type?: string;
  kind?: string;
  category?: string;
  resourceType?: string;
  title?: string;
  name?: string;
  generation?: GenerationRef;
  generationId?: string;
  generationIndex?: number;
  version?: number | string;
  digest?: string;
  contentDigest?: string;
  contentHash?: string;
  sha256?: string;
  hash?: string;
  checksum?: string;
  bytes?: number;
  size?: number;
  path?: string;
  sourcePath?: string;
  file?: string;
  artifactPath?: string;
  url?: string;
  lineageId?: string;
  familyId?: string;
  seriesId?: string;
  groupId?: string;
  role?: string;
  weight?: number | string;
  codepoints?: Array<number | string>;
  ranges?: CodepointRange[];
  dependencies?: DependencyRef[];
  dependencyComplete?: boolean;
  content?: unknown;
  data?: unknown;
  payload?: unknown;
  metadata?: Record<string, unknown>;
}

export interface ResourceManifest {
  schemaVersion?: number;
  manifestId: string;
  name?: string;
  description?: string;
  generations?: GenerationRef[];
  generationCount?: number;
  targetGeneration?: GenerationRef;
  resources: ResourceInput[];
  [key: string]: unknown;
}

export interface NormalizedDependency {
  raw: DependencyInput;
  id: string;
  claimedGenerationIndex?: number;
  lineageId?: string;
  complete: boolean;
  optional: boolean;
  reason?: string;
}

export interface NormalizedResource {
  input: ResourceInput;
  id: string;
  kind: ResourceKind;
  typeLabel: string;
  title: string;
  claimedGenerationIndex?: number;
  declaredDigest?: string;
  declaredBytes?: number;
  sourcePath?: string;
  url?: string;
  lineageId: string;
  weight?: number;
  codepoints: number[];
  ranges: CodepointRange[];
  dependencies: NormalizedDependency[];
  dependencyComplete: boolean;
}

export interface DependencyTrace {
  dependencyId: string;
  requestedGenerationIndex?: number;
  requestedGenerationId?: string;
  resolvedResourceId?: string;
  resolvedGenerationIndex?: number;
  resolvedGenerationId?: string;
  lineageId?: string;
  relation: 'same-generation' | 'cross-generation-rewritten' | 'cross-generation-retained' | 'unresolved';
  rewrite: boolean;
  complete: boolean;
  reason: string;
}

export interface ResourceMapping {
  resourceId: string;
  title: string;
  kind: ResourceKind;
  typeLabel: string;
  artifactName: string;
  artifactPath: string;
  url: string;
  digest: string;
  declaredDigest?: string;
  digestMatchesDeclared: boolean;
  bytes: number;
  generation: GenerationSpec;
  generationSource:
    | 'declared'
    | 'path-marker'
    | 'dependency-closure'
    | 'lineage-order'
    | 'target-fallback';
  status: MappingStatus;
  conflictClassification: ConflictClassification | null;
  conflictCategories: ConflictClassification[];
  conflictStatus: ConflictStatus;
  conflictReasons: string[];
  lineageId: string;
  weight?: number;
  codepointCount: number;
  dependencyCount: number;
  dependencyComplete: boolean;
  dependencyTraces: DependencyTrace[];
  requestedArtifactName?: string;
}

export interface ConflictEntry {
  resourceId: string;
  kind: ResourceKind;
  classification: ConflictClassification;
  generationIndex: number;
  generationId: string;
  status: MappingStatus;
  reason: string;
  evidence: Record<string, unknown>;
  dependencyComplete: boolean;
  candidateArtifactName: string;
  candidateUrl: string;
}

export interface GenerationConclusionByType {
  [kind: string]: {
    generationIndex: number | null;
    generationId: string | null;
    resourceCount: number;
    mappedCount: number;
    pendingCount: number;
  };
}

export interface ReleaseChecks {
  resourceCount: number;
  mappingCount: number;
  uniqueArtifactNames: number;
  duplicateArtifactNameOwners: number;
  duplicateArtifactNameEntries: Array<{ artifactName: string; resourceIds: string[] }>;
  conflictCount: number;
  conflictLimit: number;
  conflictRatioWithinLimit: boolean;
  pendingCount: number;
  pendingWithCompleteDependencies: number;
  crossGenerationEdgeCount: number;
  rewrittenCrossGenerationEdgeCount: number;
  unresolvedDependencyCount: number;
  deterministic: boolean;
}

export interface PublishTiming {
  normalizeMs: number;
  hashAndReadMs: number;
  mapMs: number;
  writeMs: number;
  totalMs: number;
}

export interface ReleaseDescriptor {
  schemaVersion: 1;
  service: 'font-generation-release-orchestrator';
  manifestId: string;
  manifestName?: string;
  manifestFingerprint: string;
  releaseKey: string;
  releaseBaseUrl: string;
  publishedAt: string;
  generationCount: number;
  targetGeneration: GenerationSpec;
  generations: GenerationSpec[];
  mappingUrl: string;
  conflictsUrl: string;
  reportUrl: string;
  totalBytes: number;
  checks: ReleaseChecks;
  conclusions: GenerationConclusionByType;
}

export interface PublishResult {
  ok: boolean;
  manifestPath?: string;
  manifestId: string;
  manifestFingerprint: string;
  releaseKey: string;
  releaseDir: string;
  releaseUrl: string;
  release: ReleaseDescriptor;
  mappings: ResourceMapping[];
  conflicts: ConflictEntry[];
  pendingAdjudication: ResourceMapping[];
  checks: ReleaseChecks;
  conclusions: GenerationConclusionByType;
  timing: PublishTiming;
}

export interface StepPlanRequest {
  resourceId: string;
  url: string;
  generationIndex: number;
  kind: ResourceKind;
  bytes: number;
  digest: string;
}

export interface StepPlan {
  manifestId: string;
  manifestFingerprint: string;
  releaseKey: string;
  fromGeneration?: GenerationSpec;
  targetGeneration: GenerationSpec;
  requests: StepPlanRequest[];
  pending: ResourceMapping[];
  rewrites: DependencyTrace[];
  totalBytes: number;
  conclusions: GenerationConclusionByType;
}

export interface ActiveResourceSnapshot {
  resourceId: string;
  artifactName: string;
  url: string;
  generationIndex: number;
  generationId: string;
  kind: ResourceKind;
  digest: string;
  bytes: number;
  status: MappingStatus;
}

export interface BrowserAudit {
  schemaVersion: 1;
  ok: boolean;
  phase: 'initial' | 'step-preload';
  bootId: string;
  manifestId: string;
  manifestFingerprint: string;
  releaseKey: string;
  fromGenerationIndex?: number;
  targetGenerationIndex: number;
  startedAt: string;
  settledAt?: string;
  durationMs?: number;
  activeResources: ActiveResourceSnapshot[];
  activeCount: number;
  generationsByType: GenerationConclusionByType;
  mixedGenerationEntries: Array<{ resourceId: string; generationIndex: number; expectedGenerationIndex: number }>;
  staleReferences: Array<{ resourceId: string; url: string; generationIndex: number; expectedGenerationIndex: number }>;
  mismatches: Array<{ resourceId: string; field: string; expected: unknown; actual: unknown }>;
  hiddenActiveCards: string[];
  failedRequests: Array<{ url: string; status?: number; error?: string }>;
  requests: Array<{
    resourceId?: string;
    url: string;
    generationIndex?: number;
    bytes: number;
    durationMs: number;
    phase: 'initial' | 'step-preload' | 'validation' | 'metadata';
  }>;
  loadedBytes: number;
  rewriteCount: number;
  pendingResourceIds: string[];
  errors: string[];
}
