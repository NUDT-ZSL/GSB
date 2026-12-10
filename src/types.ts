export interface ContractName {
  name: string;
  expectedType: string;
  role: string;
  value: string;
}

export interface SiteContract {
  version: string;
  source: string;
  globalNames: ContractName[];
}

export interface CorpusFragment {
  id: string;
  source: string;
  title: string;
  html: string;
}

export interface Corpus {
  corpusId: string;
  version: string;
  fragments: CorpusFragment[];
}

export interface SourceLocation {
  offset: number;
  line: number;
  column: number;
  excerpt: string;
}

export interface CollisionEvidence {
  code: "FRAGMENT_IDENTIFIER_COLLISION";
  category: string;
  mechanism: string;
  attribute: string;
  value: string;
  tagName: string;
  depth: number;
  ancestry: string[];
  location: SourceLocation;
}

export interface InertSameNameEvidence {
  code: "INERT_SAME_NAME_IDENTIFIER";
  category: string;
  mechanism: string;
  attribute: string;
  value: string;
  tagName: string;
  location: SourceLocation;
}

export interface SanitizerSummary {
  removedIdentifiers: number;
  removedControls: number;
  removedUnsafeNodes: number;
  changed: boolean;
}

export interface FragmentAnalysis {
  fragmentId: string;
  verdict: "collision" | "none";
  finalStatus: "accepted" | "downgraded" | "rejected";
  collisionCategories: string[];
  evidence: CollisionEvidence[];
  inertSameName: InertSameNameEvidence[];
  caseOnlyVariants: Array<{ attribute: string; value: string; location: SourceLocation }>;
  sanitizer: SanitizerSummary;
  sanitizedHtml: string;
  processingMs: number;
}

export interface ObjectReading {
  name: string;
  expectedType: string;
  actualType: string;
  tagName: string | null;
  siteObject: string | null;
  valueSignature: string;
  ownership: "site" | "fragment" | "missing";
}

export interface InteractionReading {
  identificationKey: {
    itemCount: number;
    text: string;
  };
  legendScroll: {
    index: number;
    scrollTop: number;
    activeIndex: number;
  };
  offlineMaterial: {
    href: string;
    resolvedPath: string;
  };
  speciesSearch: {
    query: string;
    result: string;
    resultCount: number;
  };
}

export interface SiteRuntimeState {
  buildId: string;
  corpusId: string;
  renderMode: string;
  processed: number;
  accepted: number;
  downgraded: number;
  rejected: number;
  analyses: Array<Pick<FragmentAnalysis, "fragmentId" | "verdict" | "finalStatus" | "collisionCategories" | "evidence" | "inertSameName" | "caseOnlyVariants" | "sanitizer" | "processingMs">>;
  objectReadings: ObjectReading[];
  interactions: InteractionReading;
  firstReadableMs: number;
}

declare global {
  interface Window {
    __SITE_STATE__?: SiteRuntimeState;
    __FIRST_READABLE_MS__?: number;
    __probeRawFragment__?: (html: string) => RawFragmentProbe;
    __resetFragmentProbe__?: () => void;
    __readLabBaseline__?: () => unknown;
    __benchmarkFragmentAnalysis__?: (sampleCount: number) => unknown;
  }
}

export interface RawFragmentProbe {
  objectReadings: ObjectReading[];
  fragmentElementCount: number;
}
