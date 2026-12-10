export type MaterialCategory = 'metal' | 'wood' | 'concrete' | 'glass' | 'plastic' | 'brick';

export interface SpecRow {
  label: string;
  value: string;
}

export interface MaterialSummary {
  id: string;
  code: string;
  name: string;
  material: MaterialCategory;
  materialLabel: string;
  specs: string[];
  primarySpec: string;
  dimensions: string;
  stock: number;
  unit: string;
  location: string;
  condition: string;
  image: string;
  images: string[];
  inspectedAt: string;
  revision: string;
}

export interface MaterialDetail extends MaterialSummary {
  description: string;
  specRows: SpecRow[];
  batch: string;
  updatedAt: string;
  stockNote: string;
  seller: string;
}

export interface FilterOption {
  value: string;
  label: string;
  count: number;
}

export interface Filters {
  material: string;
  spec: string;
}

export type SourceState = 'new' | 'reuse' | 'pending' | 'stale' | 'error' | 'missing';

export type TrustOverall = 'verified-reuse' | 'verified-new' | 'pending' | 'stale' | 'missing' | 'unverified';

export interface TrustRow {
  key: string;
  label: string;
  state: SourceState;
  detail?: string;
}

export interface DetailCacheEntry {
  data: MaterialDetail;
  revision: string;
  etag: string | null;
  lastModified: string | null;
  fetchedAt: number;
  source: 'new' | 'reuse';
  verified: boolean;
}

export interface LoadOutcome {
  entry: DetailCacheEntry | null;
  chunkState: SourceState;
  remoteRevision: string | null;
  knownUpdate: boolean;
  verified: boolean;
  error: string | null;
}

export interface ResourceSample {
  url: string;
  initiatorType: string;
  transferSize: number;
  encodedBodySize: number;
  decodedBodySize: number;
  navigation: number;
  repeated: boolean;
  at: number;
}

export interface NavigationSample {
  id: number;
  kind: string;
  startedAt: number;
  endedAt: number | null;
  resources: ResourceSample[];
  restoredAt: number | null;
}
