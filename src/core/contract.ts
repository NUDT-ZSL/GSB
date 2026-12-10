import type { ContextScope } from './types.js';

export const FRAGMENT_ROOT_CLASS = 'obs-fragment';

export const ALLOWED_TAGS = new Set([
  'span',
  'strong',
  'b',
  'em',
  'i',
  'sup',
  'sub',
  'code',
  'small',
  'time',
  'abbr',
  'mark',
]);

export const ALLOWED_ATTRIBUTES: Record<string, ReadonlySet<string>> = {
  span: new Set([
    'class',
    'data-fragment-id',
    'data-target-id',
    'data-status',
    'data-field',
    'aria-label',
    'aria-hidden',
  ]),
  strong: new Set(['class']),
  b: new Set(['class']),
  em: new Set(['class']),
  i: new Set(['class']),
  sup: new Set(['class']),
  sub: new Set(['class']),
  code: new Set(['class']),
  small: new Set(['class']),
  time: new Set(['class', 'datetime']),
  abbr: new Set(['class', 'title']),
  mark: new Set(['class']),
};

export const ALLOWED_CLASS_TOKENS = new Set([
  'obs-fragment',
  'obs-target-fragment',
  'obs-target-name',
  'obs-coordinates',
  'obs-science',
  'obs-instrument',
  'obs-station-note',
  'target-catalog-item',
  'target-name-text',
  'instrument-marker',
  'marker-dot',
  'station-note',
  'is-online',
  'is-degraded',
  'is-maintenance',
  'is-offline',
  'is-unknown',
]);

export const ALLOWED_STATUS = new Set(['online', 'degraded', 'maintenance', 'offline', 'unknown']);

export const CONTEXT_SCOPES: Record<'catalog' | 'schedule' | 'export', ContextScope> = {
  catalog: {
    id: 'catalog',
    label: '目标目录列表',
    hostSelector: '#catalog-list',
    slotSelector: '.catalog-fragment-slot',
    originPath: 'station-submission:schedule/chart-annotation',
    insertionPath: 'catalog-list > li.catalog-row > .catalog-fragment-slot',
  },
  schedule: {
    id: 'schedule',
    label: '排程面板',
    hostSelector: '#schedule-context',
    slotSelector: '.chart-annotation-slot',
    chartContainerSelector: '.chart-container',
    originPath: 'schedule-list > article.schedule-card > .chart-container > .chart-annotation-slot',
    insertionPath: 'schedule-list > article.schedule-card > .chart-container > .chart-annotation-slot',
  },
  export: {
    id: 'export',
    label: '导出预览',
    hostSelector: '#export-context',
    slotSelector: '.export-fragment-slot',
    originPath: 'station-submission:schedule/chart-annotation',
    insertionPath: 'export-sheet > article.export-row > .export-fragment-slot',
  },
};

export const CONTEXT_ORDER = ['catalog', 'schedule', 'export'] as const;

export function isAllowedTagName(tag: string): boolean {
  return ALLOWED_TAGS.has(tag.toLowerCase());
}
