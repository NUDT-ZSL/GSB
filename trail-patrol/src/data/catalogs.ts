export interface PhotoRecord {
  id: string;
  segmentId: string;
  pointId: string;
  pointOrder: number;
  title: string;
  facilityType: string;
  conditionNote: string;
  capturedAt: string;
  thumb: string;
  src: string;
  width: number;
  height: number;
  hue: number;
}

export interface PhotoCatalog {
  meta: { scale: number; generatedAt: string; count: number };
  photos: PhotoRecord[];
}

export interface ClimateRecord {
  id: string;
  segmentId: string;
  month: number;
  temperatureC: number;
  rainfallMm: number;
  windKmh: number;
  humidityPct: number;
  observedAt: string;
}

export interface ClimateCatalog {
  meta: { scale: number; generatedAt: string; count: number };
  records: ClimateRecord[];
}

export function loadPhotoCatalog(): Promise<PhotoCatalog> {
  return import('./photo-catalog.json').then((module) => module.default as PhotoCatalog);
}

export function loadClimateCatalog(): Promise<ClimateCatalog> {
  return import('./climate-data.json').then((module) => module.default as ClimateCatalog);
}
