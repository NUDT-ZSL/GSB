import type { InternalNamesManifest } from '../engine/types';

/**
 * 随题给定的内部设计令牌与调试开关名称清单。
 * 对外托管产物按此清单逐条核对，命中条目数必须为零（要求 3）。
 */
export const INTERNAL_NAMES: InternalNamesManifest = {
  manifestVersion: '2026-12-11',
  designTokens: [
    '--wb-internal-spacing-scale',
    '--wb-internal-ink-palette',
    '--wb-internal-accent-secret',
    '--wb-internal-rhythm',
    '--wb-internal-grid-gutter',
  ],
  debugFlags: [
    '--wb-debug-outline',
    '--wb-degg-source-trace',
    '--wb-debug-force-condensed',
    '--wb-debug-dump-cascade',
  ],
};

/** 名称清单中全部条目的扁平集合，供构建剥离与产物扫描复用同一份事实。 */
export const ALL_INTERNAL_NAMES: readonly string[] = [
  ...INTERNAL_NAMES.designTokens,
  ...INTERNAL_NAMES.debugFlags,
];
