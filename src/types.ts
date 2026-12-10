export type ConclusionCode = 'reuse' | 'repair' | 'downgrade' | 'remove';

export interface DimensionInfo {
  lengthMm: number;
  widthMm: number;
  heightMm: number;
  volumeM3: number;
  text: string;
}

export interface InspectionInfo {
  conclusionCode: ConclusionCode;
  conclusionLabel: string;
  grade: string;
  checkedAt: string;
  inspector: string;
  summary: string;
}

export interface PhotoInfo {
  widthPx: number;
  heightPx: number;
  caption: string;
  src: string;
}

export interface ComponentRecord {
  schema: string;
  dataset: string;
  key: string;
  recordNo: string;
  componentId: string;
  building: string;
  locationCode: string;
  locationLabel: string;
  floorLabel: string;
  materialCode: string;
  materialCategory: string;
  dimensions: DimensionInfo;
  inspection: InspectionInfo;
  photo: PhotoInfo;
  remark: string;
  reuseRecommendation: string;
}

export interface CatalogIndexItem {
  k: string;
  no: string;
  id: string;
  b: string;
  code: string;
  loc: string;
  floor: string;
  matCode: string;
  mat: string;
  dims: [number, number, number];
  conclusionCode: ConclusionCode;
  conclusion: string;
}

export interface LocationOption {
  code: string;
  label: string;
  building: string;
  floor: string;
  count: number;
}

export interface CatalogIndex {
  schema: string;
  dataset: string;
  label: string;
  count: number;
  generatedAt: string;
  locations: LocationOption[];
  items: CatalogIndexItem[];
}

export interface OpenSample {
  key: string;
  recordNo: string;
  componentId: string;
  clickAt: number;
  requestStartAt: number | null;
  dataAt: number | null;
  commitAt: number;
  frameAt: number;
  paintAt: number;
  latencyMs: number;
  firstFrameRatio: number;
  source: 'cache' | 'network';
  complete: boolean;
  error?: string;
}

export interface WorkbenchApi {
  ready: boolean;
  dataset: string;
  timing: {
    scriptAt: number;
    indexStartAt: number;
    indexResponseAt: number | null;
    renderAt: number | null;
    readyAt: number | null;
  };
  openSamples: OpenSample[];
  lastOpen: OpenSample | null;
  getFilteredKeys: () => string[];
  getRecord: (key: string) => ComponentRecord | undefined;
  openRecord: (key: string) => Promise<OpenSample>;
  closeDetail: () => void;
  resetFilters: () => void;
  getReuseKeys: () => string[];
}

declare global {
  interface Window {
    __WORKBENCH__?: WorkbenchApi;
  }
}
