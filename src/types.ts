export interface ImageRef {
  src: string;
  width: number;
  height: number;
  alt: string;
}

export interface ExhibitSummary {
  id: string;
  title: string;
  fragment: string;
}

export interface Exhibit {
  id: string;
  title: string;
  description: string;
  eraTags: string[];
  hero: ImageRef;
  lineArt: ImageRef;
  primitiveCount: number;
  accession?: string;
}

export interface ExhibitIndex {
  schema: 1;
  dataset: "base" | "scale";
  version: string;
  generatedAt: string;
  totalExhibits: number;
  totalPrimitives: number;
  first: Exhibit;
  items: ExhibitSummary[];
}

export interface Asset {
  blob: Blob;
  fromCache: boolean;
  bytes: number;
}

export interface SwitchMetric {
  id: string;
  reason: "initial" | "next" | "previous" | "jump" | "auto";
  bytes: number;
  firstImageMs: number;
  readyMs: number;
  failedHero: boolean;
  failedLine: boolean;
}

export interface ZoomMetric {
  latencyMs: number;
  at: number;
}

export interface ExhibitMetrics {
  dataset: string;
  version: string;
  navigationStart: number;
  interactiveAt: number | null;
  initial: SwitchMetric | null;
  switches: SwitchMetric[];
  zoom: ZoomMetric[];
  cache: {
    networkBytes: number;
    cacheHits: number;
    networkFetches: number;
  };
  memorySample: number | null;
}
