export type ProfileId = 'single-segment' | 'empty-profile' | 'duplicate-marks';
export type RouteId = 'profile' | 'legend';
export type LoadStatus = 'loading' | 'ready' | 'error';
export type LegendStatus = 'loading' | 'ready' | 'error' | 'syncing';

export type Point = [number, number];

export interface ScaleLevel {
  index: number;
  id: string;
  label: string;
  factor: number;
}

export interface LabelAnchor {
  id: string;
  layerId: string;
  lithologyKey: string;
  x: number;
  y: number;
  role: string;
  fallbackText: string;
}

export interface ProfileLayer {
  id: string;
  lithologyKey: string;
  name: string;
  polygon: Point[];
  symbolPosition: { x: number; y: number };
  label: LabelAnchor;
}

export interface BoundaryLine {
  id: string;
  kind: string;
  points: Point[];
  fromLayer: string | null;
  toLayer: string | null;
}

export interface MarkRecord {
  recordNo: string;
  occurrenceId: string;
  groupId: string;
  markerCode: string;
  sequence: number;
  duplicateIndex: number;
  duplicateCount: number;
  x: number;
  y: number;
  sourceBatch: string;
  note: string;
}

export interface StationLine {
  id: string;
  kind: string;
  points: Point[];
  label: string;
}

export interface ProfileDocument {
  schema: string;
  id: ProfileId;
  title: string;
  boundaryForm: 'single-segment' | 'empty' | 'duplicate-marks';
  description: string;
  coordinateSystem: string;
  extent: { width: number; height: number };
  scaleLevels: ScaleLevel[];
  stationLine: StationLine | null;
  layers: ProfileLayer[];
  boundaries: BoundaryLine[];
  labels: LabelAnchor[];
  marks: MarkRecord[];
}

export interface LegendEntry {
  key: string;
  code: string;
  name: string;
  color: string;
  shape: string;
  symbolPath: string;
  replaced?: boolean;
}

export interface LegendManifest {
  schema: string;
  version: string;
  contentId: string;
  title: string;
  sheetPath: string;
  entries: LegendEntry[];
  mappings: Record<string, string>;
  replacementNote?: string;
  assetHashes?: Record<string, string>;
}

export interface LegendAsset {
  path: string;
  hash: string;
  text: string;
  blobUrl: string;
}

export interface LegendBundle {
  manifest: LegendManifest;
  manifestHash: string;
  assets: Map<string, LegendAsset>;
  sheetAsset: LegendAsset;
}

export interface ZoomTiming {
  revision: number;
  layoutMs: number;
  paintMs: number;
}

export interface WorkbenchState {
  route: RouteId;
  profileId: ProfileId;
  scaleIndex: number;
  legendEnabled: boolean;
  profile: ProfileDocument | null;
  profileStatus: LoadStatus;
  profileError: string | null;
  legend: LegendBundle | null;
  legendStatus: LegendStatus;
  legendError: string | null;
  ready: boolean;
  readyAtMs: number | null;
  zoomRevision: number;
  returnCount: number;
}

export interface GeometryItem {
  id: string;
  tag: string;
  rect: { x: number; y: number; width: number; height: number };
  center: { x: number; y: number };
  transform: string | null;
  d: string | null;
  x: string | null;
  y: string | null;
}

export interface ConsistencyReport {
  ok: boolean;
  version: string | null;
  contentId: string | null;
  layerCount: number;
  mismatchCount: number;
  staleHitCount: number;
  mismatches: string[];
}
