export type UseMode = "external" | "fragment" | "inline";

export type DefectKind =
  | "none"
  | "external-source"
  | "fragment-shift"
  | "fragment-text"
  | "fragment-missing"
  | "inline-cascade"
  | "external-resource"
  | "active-content";

export interface LegendItem {
  label: string;
  color: string;
  x: number;
  y: number;
}

export interface OutlinePrimitive {
  kind: "path" | "rect" | "circle" | "polygon" | "line" | "ellipse";
  geometry: string;
}

export interface ExpectedPresentation {
  outline: {
    viewBox: [number, number, number, number];
    primitives: OutlinePrimitive[];
    primitiveCount: number;
  };
  legend: {
    labels: string[];
    region: { x: number; y: number; width: number; height: number };
    rowBaselines: number[];
    fontSize: number;
  };
  contentBBox: { x: number; y: number; width: number; height: number };
}

export interface SourceDeclaration {
  mode: "external";
  uri: string;
}

export interface FragmentManifestEntry {
  id: string;
  family: number;
  edition: number;
  title: string;
  svgFile: string;
  svgSha256: string;
  fragmentRef: string;
  declaredSource: SourceDeclaration;
  defect: DefectKind;
  expected: ExpectedPresentation;
}

export interface CorpusManifest {
  schemaVersion: 1;
  corpusId: "baseline" | "scale3";
  generatedAt: string;
  sourcePolicy: {
    origin: string;
    pathPrefix: string;
    description: string;
  };
  fragments: FragmentManifestEntry[];
}

export interface ReferenceDecision {
  fragmentId: string;
  verdict: "release" | "reject";
  defect: DefectKind;
  reason:
    | "none"
    | "external-source-out-of-bounds"
    | "fragment-reuse-presentation-deviation";
}

export type ModeObservationVerdict = "ok" | "deviation" | "source-out-of-bounds";

export interface ModeObservation {
  mode: UseMode;
  pagePath: string;
  sourceLocator: string;
  sourceKind: "same-origin" | "external" | "fragment-reference" | "inline";
  rendered: boolean;
  outlineConsistency: number;
  legendConsistency: number;
  contentBBox: { x: number; y: number; width: number; height: number } | null;
  geometryDeltaFromReference: number | null;
  screenshotSha256: string | null;
  externalRequests: number;
  scriptEvents: number;
  verdict: ModeObservationVerdict;
}

export interface RejectionLocator {
  mode: UseMode;
  sourceLocator: string;
  category: "external-source-out-of-bounds" | "fragment-reuse-presentation-deviation";
  metric:
    | "same-origin-policy"
    | "source-integrity"
    | "external-resource"
    | "active-content"
    | "outline-consistency"
    | "legend-consistency"
    | "mode-geometry-delta";
  measured: number | string | null;
  threshold: number | string | null;
  detail: string;
}

export interface FragmentDecision {
  fragmentId: string;
  family: number;
  title: string;
  publicAlias: string;
  verdict: "release" | "reject";
  trustedSource: {
    uri: string;
    sha256: string;
    mode: UseMode;
  } | null;
  rejectionLocators: RejectionLocator[];
  modes: ModeObservation[];
  maxModeGeometryDelta: number;
  minOutlineConsistency: number;
  minLegendConsistency: number;
  decisionBasis:
    | "same-origin-source-and-three-mode-render-match"
    | "external-source-out-of-bounds"
    | "fragment-reuse-presentation-deviation";
  rawProbe?: {
    externalRequests: number;
    scriptEvents: number;
    blockedHosts: string[];
  };
}

export interface BrowserPageAudit {
  pagePath: string;
  mode: "public" | "preview" | "editor" | "dashboard";
  status: number;
  requests: number;
  externalRequests: number;
  scriptRequests: number;
  scriptParsedEvents: number;
  scriptElements: number;
  inlineEventHandlers: number;
  pageErrors: number;
  loadMs: number;
}

export interface SessionAudit {
  schemaVersion: 1;
  runId: string;
  startedAt: string;
  baseUrl: string;
  chromium: {
    version: string;
    executablePath: string;
    librariesPath: string;
  };
  viewport: { width: number; height: number };
  coldCache: {
    freshContext: boolean;
    serviceWorkersBlocked: boolean;
    cacheBustQuery: boolean;
    responseCacheControl: string;
  };
  pages: BrowserPageAudit[];
  totals: {
    pages: number;
    requests: number;
    externalRequests: number;
    scriptRequests: number;
    scriptParsedEvents: number;
    scriptElements: number;
    inlineEventHandlers: number;
    pageErrors: number;
  };
  externalUrls: string[];
  elapsedMs: number;
}

export interface PixelMetrics {
  outlineConsistency: number;
  legendConsistency: number;
  contentBBox: { x: number; y: number; width: number; height: number } | null;
  screenshotSha256: string;
}

export interface PipelinePerformance {
  corpusId: "baseline" | "scale3";
  fragments: number;
  buildMs: number;
  adjudicateMs: number;
  totalMs: number;
  nodePeakRssBytes: number;
  treePeakRssBytes: number;
  browserPageWorkers: number;
  decisions: {
    release: number;
    reject: number;
  };
  metrics: {
    minOutlineConsistency: number;
    minLegendConsistency: number;
    maxModeGeometryDelta: number;
    legitimateRejected: number;
    legitimateTotal: number;
    falsePositiveRate: number;
  };
}
