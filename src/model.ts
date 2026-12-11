export type VisibilityCategory =
  | "collapsed-ancestor"
  | "overlay-occluded"
  | "style-hidden";

export type HiddenStyle = "opacity" | "visibility" | "clip";

export interface TextBlock {
  id: string;
  text: string;
  role: "paragraph" | "summary" | "formula" | "long" | "empty";
  label: string;
  start: number;
  end: number;
}

export type Section =
  | {
      kind: "paragraph";
      block: TextBlock;
    }
  | {
      kind: "formula";
      block: TextBlock;
    }
  | {
      kind: "fold";
      id: string;
      title: string;
      summary: TextBlock;
      body: TextBlock[];
      open: boolean;
    }
  | {
      kind: "occluded";
      id: string;
      title: string;
      body: TextBlock[];
    }
  | {
      kind: "suppressed";
      id: string;
      title: string;
      hiddenStyle: HiddenStyle;
      block: TextBlock;
    };

export interface MaterialEntry {
  key: string;
  sourceId: string;
  revision: number;
  title: string;
  topic: string;
  text: string;
  sections: Section[];
  edgeCase?: "empty" | "single-formula" | "long" | "duplicate-id";
}

export interface Corpus {
  version: string;
  scale: 1 | 3;
  keywords: string[];
  entries: MaterialEntry[];
}

export interface TextMatch {
  key: string;
  start: number;
  end: number;
  text: string;
}

export interface MatchLocation {
  entryOffsetStart: number;
  entryOffsetEnd: number;
  blockId: string;
  blockLabel: string;
  section: string;
  offsetInBlock: number;
  relativeTop: number;
}

export interface VisibilityVerdict {
  visible: boolean;
  category: VisibilityCategory | null;
  evidence: string;
  location: MatchLocation;
  rectCount: number;
}

export interface AdjudicatedMatch extends TextMatch {
  id: string;
  status: "visible" | "invisible";
  reason: VisibilityCategory | null;
  evidence: string;
  location: MatchLocation;
}

export interface SearchEntryResult {
  entryKey: string;
  sourceId: string;
  revision: number;
  title: string;
  duplicateId: boolean;
  edgeCase: MaterialEntry["edgeCase"];
  matches: AdjudicatedMatch[];
  visibleCount: number;
  invisibleCount: number;
}

export interface SearchResult {
  keyword: string;
  normalizedKeyword: string;
  mode: "case-insensitive-non-overlapping";
  entriesScanned: number;
  scannedRange: {
    first: string;
    last: string;
    count: number;
  };
  hitEntries: SearchEntryResult[];
  hitEntryCount: number;
  matchCount: number;
  visibleCount: number;
  invisibleCount: number;
  reasonCounts: Record<VisibilityCategory, number>;
}

export interface SearchRunMetric {
  sequence: number;
  keyword: string;
  source: "submit" | "debounce" | "benchmark" | "api" | "initial";
  startedAt: number;
  completedAt: number;
  durationMs: number;
  hitEntryCount: number;
  matchCount: number;
  stalled: boolean;
  phases?: {
    scanAndAdjudicateMs: number;
    resultRenderMs: number;
    paintWaitMs: number;
  };
}

export interface StallSummary {
  id: string;
  detectedAt: string;
  thresholdMs: number;
  durationMs: number;
  trigger: "search" | "long-task" | "simulated";
  keywords: string[];
  entryRange: {
    first: string;
    last: string;
    count: number;
  };
  affectedEntryIds: string[];
  releaseDecision: "hold-for-review";
  note: string;
}

export interface AuditExport {
  generatedAt: string;
  corpusVersion: string;
  scale: number;
  keyword: string;
  result: SearchResult;
  metrics: {
    searchCount: number;
    p95Ms: number;
    maxMs: number;
    jsHeapUsedBytes: number | null;
    jsHeapLimitBytes: number | null;
  };
  stallSummary: StallSummary | null;
}
