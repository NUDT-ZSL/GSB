export interface AnnotationRecord {
  id: string;
  rowId: string;
  hanzi: string;
  pinyin: string;
  candidates: string[];
  chosenIndex: number;
  cells: number[];
}

export interface BrailleEntry {
  id: string;
  sourceEntryId?: string;
  order: number;
  pageId: string;
  pageNumber: number;
  rowInPage: number;
  title: string;
  sourceText: string;
  cellsPerRow: number;
  cells: number[];
  braille: string;
  annotationId: string | null;
  revisionCode: string;
  proofState: "pending" | "reviewing" | "checked";
}

export interface PaginationInfo {
  pageId: string;
  pageNumber: number;
  totalPages: number;
  startOrder: number;
  endOrder: number;
  hint: string;
}

export interface BatchIndex {
  schema: "gsb-braille-batch/v1";
  batchId: string;
  dataRevision: string;
  generatedAt: string;
  scale: "base-240" | "scale3-720";
  entryCount: number;
  annotationCount: number;
  cellsPerRow: number;
  pageSize: number;
  pages: PaginationInfo[];
  annotations: AnnotationRecord[];
  initialEntries: BrailleEntry[];
  chunkFiles: string[];
  counts: { entries: number; annotations: number; pages: number };
}

export interface EntryChunk {
  schema: "gsb-braille-entry-chunk/v1";
  batchId: string;
  chunkIndex: number;
  entries: BrailleEntry[];
}

export interface ClsRecord {
  startTime: number;
  value: number;
  hadRecentInput: boolean;
  sources: string[];
}

export interface FirstCorrectMarker {
  navigationStartMs: number;
  firstContentfulPaintMs: number | null;
  firstVisibleFrameMs: number | null;
  firstCorrectDotMs: number;
  fontLoadCalledAt: number;
  fontEffectiveAt: number | null;
  fontCheckAtFirstCorrect: boolean;
  unstyledWindowMs: number | null;
  verifiedDots: number;
  verificationOk: boolean;
  mismatches: string[];
}

export interface GeometrySnapshot {
  at: number;
  activeRowTop: number;
  activeRowBottom: number;
  listScrollTop: number;
  previewTop: number;
  legendTop: number;
  hintTop: number;
}

export interface ImeUpdateSample {
  seq: number;
  phase: string;
  dataLength: number;
  eventToFrameMs: number;
  handlerMs: number;
}

export interface ImeSessionObservation {
  seq: number;
  sessionId: string;
  kind: "commit" | "cancel";
  annotationId: string;
  dispatchAt: number;
  terminalScreenAt: number;
  responseMs: number;
  handlerMs: number;
  updateCount: number;
  maxUpdateMs: number;
  clsDelta: number;
  rowJumpPx: number;
  regionShiftPx: number;
  geometryBefore: GeometrySnapshot;
  geometryAfter: GeometrySnapshot;
  previewSignature: string;
  restored: boolean;
}

export interface ImeReplayResult {
  sequenceId: string;
  interactionStart: number;
  interactionEnd: number;
  totalSessions: number;
  commitSessions: number;
  cancelSessions: number;
  sessions: ImeSessionObservation[];
  updateSamples: ImeUpdateSample[];
  clsTotal: number;
  clsWithoutRecentInput: number;
  rowJumpCount: number;
  maxRowJumpPx: number;
  maxRegionShiftPx: number;
}

export interface BuildInfo {
  schema: "gsb-braille-build/v1";
  buildId: string;
  builtAt: string;
  projectRoot: string;
  gitHead: string | null;
  gitDirty: boolean;
  dataRevision: string;
  sampleFile: string;
  sampleSha256: string;
  entryCount: number;
  annotationCount: number;
  resourceFingerprint: string;
  resources: { path: string; bytes: number; sha256: string }[];
  sourceFingerprint: string;
}

export interface BrailleAppApi {
  getFirstMarker: () => FirstCorrectMarker | null;
  getReady: () => ReadyState;
  getClsSince: (startTime: number) => ClsRecord[];
  getCls: () => ClsRecord[];
  snapshotGeometry: () => GeometrySnapshot;
  runImeSequence: (sequence: unknown) => Promise<ImeReplayResult>;
  loadPaginationLegend: () => Promise<{ requestedAt: number; complete: boolean; naturalWidth: number }>;
  selectRow: (rowId: string) => void;
  getBuildInfo: () => BuildInfo | null;
}

export interface ReadyState {
  ready: boolean;
  totalEntries: number;
  renderedEntries: number;
  chunksLoaded: number;
  chunksTotal: number;
  activeRowId: string | null;
  error: string | null;
}
