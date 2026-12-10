import type { TensileDebugApi } from './debug-api';

declare global {
  interface Window {
    __TENSILE_PREVIEW__?: TensileDebugApi;
  }
}

export {};
