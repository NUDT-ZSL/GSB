/// <reference types="vite/client" />

declare const __EXPORT_CONDITION__: 'lite' | 'full';
declare const __DATA_SCALE__: number;
declare const __BUILD_ID__: string;
declare const __SOURCE_FINGERPRINT__: string;

interface InputLatencySample {
  id: number;
  kind: string;
  inputAt: number;
  frameAt: number;
  latencyMs: number;
}

interface TrailRuntimeState {
  ready: boolean;
  readyAtMs: number | null;
  buildId: string;
  exportCondition: 'lite' | 'full';
  dataScale: number;
  renderedPoints: number;
  renderedAnnotations: number;
  view: { scale: number; offsetX: number; offsetY: number; width: number; height: number } | null;
  panel: string | null;
  online: boolean;
}

interface Window {
  __TRAIL_PERF__?: {
    reset: () => void;
    noteInput: (kind: string, timestamp?: number) => number;
    noteFrame: (timestamp?: number) => void;
    samples: InputLatencySample[];
    pendingCount: number;
    getStats: (thresholdMs: number) => {
      count: number;
      p50: number;
      p95: number;
      max: number;
      overThreshold: number;
      overRatio: number;
      samples: InputLatencySample[];
    };
  };
  __TRAIL_STATE__?: TrailRuntimeState;
}
