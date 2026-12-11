import { attributeFragments } from '../engine/attribution';
import { normalizeFragments } from '../engine/normalize';
import type { Fragment } from '../engine/types';

/**
 * 浏览器侧归属裁定计时入口：从片段提交到归属结论返回。
 * 与构建期引擎同一份实现，保证耗时测量针对真实裁定路径（要求 5）。
 */
export function timeAttribution(fragments: Fragment[], corpusId: string): number {
  const start = performance.now();
  const normalized = normalizeFragments(fragments);
  attributeFragments(normalized.fragments, corpusId);
  return performance.now() - start;
}

declare global {
  interface Window {
    __wbTimeAttribution?: typeof timeAttribution;
    __wbFragments?: Fragment[];
  }
}

export function exposeAttributionTimer(fragments: Fragment[]): void {
  window.__wbFragments = fragments;
  window.__wbTimeAttribution = timeAttribution;
}
