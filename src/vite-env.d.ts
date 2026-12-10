/// <reference types="vite/client" />

import type { BuildMeta } from './cnote/types';

declare global {
  const __BUILD_META__: BuildMeta;
  interface Window {
    __CNOTE_ACCEPTANCE__?: unknown;
    __CNOTE_APP__?: unknown;
    __PERF__?: Record<string, unknown>;
    __SCROLL_PROBE__?: unknown;
    __SEEN_IDS__?: Set<string>;
    __LIST_READY__?: boolean;
    __APP_READY__?: boolean;
  }
}

export {};
