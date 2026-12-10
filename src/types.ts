export interface Resolution {
  width: number;
  src: string;
}

export interface ChartData {
  labels: string[];
  values: number[];
}

export interface Exhibit {
  id: string;
  ordinal: number;
  title: string;
  theme: string;
  summary: string;
  batchId: string;
  palette: {
    skyTop: string;
    skyBottom: string;
    glow: string;
    window: string;
  };
  poster: string;
  resolutions: Resolution[];
  chart: ChartData;
  animationLayers: number;
  animationDensity: number;
}

export interface CorpusProfile {
  schema: string;
  profile: 'standard' | 'scale';
  batchId: string;
  mediaCount: number;
  contentDate: string;
  fingerprint: string;
  exhibits: Exhibit[];
}

export interface BlockCheck {
  id: string;
  textLength: number;
  visible: boolean;
  rect: { x: number; y: number; width: number; height: number };
}

export interface PixelCheck {
  sampledPixels: number;
  meanBrightness: number;
  brightnessVariance: number;
  nonConstantRatio: number;
  hash: number;
}

export interface CanvasCheck {
  backingWidth: number;
  backingHeight: number;
  cssWidth: number;
  cssHeight: number;
}

export interface ResidencySnapshot {
  domElements: number;
  mediaNodes: number;
  trackedListeners: number;
  activeControllers: number;
  timers: number;
  animationFrames: number;
  observers: number;
  objectUrls: number;
  trackedObjects: number;
  animationTicks: number;
}

export interface ReadyRecord {
  round: number;
  startedAt: number;
  readyAt: number;
  latencyMs: number;
  blocks: BlockCheck[];
  canvas: CanvasCheck;
  pixel: PixelCheck;
  residency: ResidencySnapshot;
}
