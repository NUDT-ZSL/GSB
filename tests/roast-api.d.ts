export interface RoastTestApi {
  snapshot: () => Record<string, any>;
  flush: () => void;
  getLedger: () => Record<string, any>;
  navigate: (index: number, options?: Record<string, unknown>) => unknown;
}

declare global {
  interface Window {
    __ROAST__: RoastTestApi;
    __ROAST_WORKBENCH__: RoastTestApi;
  }
}

export {};
