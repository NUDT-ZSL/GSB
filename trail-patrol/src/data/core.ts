import rawCore from './core-data.json';

export interface SegmentInfo {
  id: string;
  name: string;
  terrain: string;
  lengthM: number;
  anchor: [number, number];
  elevationM: number;
  order: number;
}

export interface TrailPoint {
  id: string;
  segmentId: string;
  order: number;
  x: number;
  y: number;
  elevationM: number;
  distanceM: number;
}

export interface AnnotationRecord {
  id: string;
  segmentId: string;
  pointOrder: number;
  x: number;
  y: number;
  title: string;
  body: string;
  author: string;
  createdAt: string;
  updatedAt: string;
  source: 'seed' | 'user';
}

interface RawCoreData {
  meta: {
    project: string;
    scale: number;
    generatedAt: string;
    coordinateSystem: string;
    encoding: string;
    counts: { segments: number; points: number; annotations: number };
  };
  segments: SegmentInfo[];
  points: Array<[number, number, number, number, number, number]>;
  annotations: Array<[number, number, number, number, number, string, string, string, string]>;
}

const core = rawCore as RawCoreData;

export const coreMeta = core.meta;
export const segments: SegmentInfo[] = core.segments;

export const trailPoints: TrailPoint[] = core.points.map((row) => ({
  id: `TP-${String(row[0] + 1).padStart(5, '0')}`,
  segmentId: segments[row[1]].id,
  order: row[0],
  x: row[2],
  y: row[3],
  elevationM: row[4],
  distanceM: row[5],
}));

export const seedAnnotations: AnnotationRecord[] = core.annotations.map((row) => ({
  id: `AN-${String(row[0] + 1).padStart(4, '0')}`,
  segmentId: segments[row[1]].id,
  pointOrder: row[2],
  x: row[3],
  y: row[4],
  title: row[5],
  body: row[6],
  author: row[7],
  createdAt: row[8],
  updatedAt: row[8],
  source: 'seed',
}));

export const WORLD_BOUNDS = { minX: 0, minY: 0, maxX: 1000, maxY: 800 } as const;
