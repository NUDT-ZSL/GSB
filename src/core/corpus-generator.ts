import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { parseStylesheet } from './css-syntax.js';
import { generateLabelSets, mulberry32 } from './preview-data.js';
import type {
  DeclarationEntryInput,
  FailureCode,
  ReferenceRecord,
  StyleBatchFile,
  StyleReferenceFile,
} from './types.js';

export interface RefExpect {
  name: string;
  value: string | null;
  status: 'effective' | 'ineffective';
  reasonCode?: FailureCode | null;
  expansions?: { name: string; value: string }[];
  traceVariables?: string[];
  traceSourceKeys?: string[];
  coveredByKey?: string;
}

export interface DeclSpec {
  key?: string;
  raw: string;
  ref?: RefExpect;
  uncovered?: boolean;
  release?: 'keep' | 'drop' | 'fix';
  fixRaw?: string;
  fixRef?: RefExpect;
}

export interface RuleSpec {
  key: string;
  selector: string;
  note: string;
  decls: DeclSpec[];
}

const eff = (name: string, value: string | null, extra: Partial<RefExpect> = {}): RefExpect => ({
  name,
  value,
  status: 'effective',
  reasonCode: null,
  ...extra,
});

const bad = (name: string, value: string | null, reasonCode: FailureCode, extra: Partial<RefExpect> = {}): RefExpect => ({
  name,
  value,
  status: 'ineffective',
  reasonCode,
  ...extra,
});

const shadow = (ox: string, oy: string, blur: string, color: string): { name: string; value: string }[] => [];

function shadowValue(ox: number, oy: number, blur: number, spread: number, color: string): string {
  return `${ox}px ${oy}px ${blur}px ${spread}px ${color}`;
}

function buildCuratedRules(): RuleSpec[] {
  const rules: RuleSpec[] = [];

  rules.push({
    key: 'root',
    selector: ':root',
    note: '设计令牌与自定义属性回退根',
    decls: [
      { key: 'root.font-size', raw: 'font-size: 16px', ref: eff('font-size', '16px') },
      { key: 'root.map-font-family', raw: '--map-font-family: "Noto Sans SC", "Noto Sans CJK SC", sans-serif', ref: eff('--map-font-family', '"Noto Sans SC", "Noto Sans CJK SC", sans-serif') },
      { key: 'root.serif-family', raw: '--map-serif-family: "Noto Serif SC", "Songti SC", serif', ref: eff('--map-serif-family', '"Noto Serif SC", "Songti SC", serif') },
      { key: 'root.color-ink', raw: '--color-ink: #1f2a37', ref: eff('--color-ink', '#1f2a37') },
      { key: 'root.color-elevation', raw: '--color-elevation: #7a4a1e', ref: eff('--color-elevation', '#7a4a1e') },
      { key: 'root.color-water', raw: '--color-water: #1d6fa5', ref: eff('--color-water', '#1d6fa5') },
      { key: 'root.color-road', raw: '--color-road: #b06a2c', ref: eff('--color-road', '#b06a2c') },
      { key: 'root.color-village', raw: '--color-village: #334155', ref: eff('--color-village', '#334155') },
      { key: 'root.color-rescue', raw: '--color-rescue: #c0392b', ref: eff('--color-rescue', '#c0392b') },
      { key: 'root.halo-alpha', raw: '--halo-color: rgba(255, 255, 255, 0.92)', ref: eff('--halo-color', 'rgba(255, 255, 255, 0.92)') },
      { key: 'root.elevation-size', raw: '--elevation-size: 12px', ref: eff('--elevation-size', '12px') },
      { key: 'root.label-size', raw: '--label-size: 13px', ref: eff('--label-size', '13px') },
      { key: 'root.dense-size', raw: '--dense-size: 11px', ref: eff('--dense-size', '11px') },
      { key: 'root.halo', raw: '--halo: rgba(255, 255, 255, 0.9)', ref: eff('--halo', 'rgba(255, 255, 255, 0.9)') },
      {
        key: 'root.halo-chain',
        raw: '--halo-color-chain: var(--halo, rgba(255, 255, 255, 0.85))',
        ref: eff('--halo-color-chain', 'rgba(255, 255, 255, 0.9)', {
          traceVariables: ['--halo'],
          traceSourceKeys: ['root.halo'],
        }),
      },
    ],
  });

  rules.push({
    key: 'base-label',
    selector: '.map-label',
    note: '全部地形注记的基础样式',
    decls: [
      { key: 'base.position', raw: 'position: absolute', ref: eff('position', 'absolute') },
      {
        key: 'base.font-family', raw: 'font-family: var(--map-font-family)',
        ref: eff('font-family', 'noto sans sc, noto sans cjk sc, sans-serif', {
          traceVariables: ['--map-font-family'], traceSourceKeys: ['root.map-font-family'],
        }),
      },
      { key: 'base.font-size', raw: 'font-size: 13px', ref: eff('font-size', '13px') },
      {
        key: 'base.color', raw: 'color: var(--color-ink)',
        ref: eff('color', '#1f2a37', { traceVariables: ['--color-ink'], traceSourceKeys: ['root.color-ink'] }),
      },
      { key: 'base.line-height', raw: 'line-height: 1.35', ref: eff('line-height', '1.35') },
      { key: 'base.white-space', raw: 'white-space: nowrap', ref: eff('white-space', 'nowrap') },
      { key: 'base.text-align', raw: 'text-align: center', ref: eff('text-align', 'center') },
      { key: 'base.pointer-events', raw: 'pointer-events: none', ref: eff('pointer-events', 'none') },
      { key: 'base.text-shadow', raw: 'text-shadow: 0 1px 2px rgba(0, 0, 0, 0.55)', ref: eff('text-shadow', shadowValue(0, 1, 2, 0, 'rgba(0, 0, 0, 0.55)')) },
      { key: 'base.letter-spacing', raw: 'letter-spacing: 0.2px', ref: eff('letter-spacing', '0.2px') },
    ],
  });

  rules.push({
    key: 'elevation',
    selector: '.label-elevation',
    note: '高程注记：重复声明与 font 简写覆盖导致字号对不上',
    decls: [
      {
        key: 'ce.font-family', raw: 'font-family: var(--map-serif-family)', release: 'drop',
        ref: bad('font-family', 'noto serif sc, songti sc, serif', 'duplicate-covered', {
          traceVariables: ['--map-serif-family'], traceSourceKeys: ['root.serif-family'],
          coveredByKey: 'ce.font',
        }),
      },
      {
        key: 'ce.color', raw: 'color: var(--color-elevation)',
        ref: eff('color', '#7a4a1e', { traceVariables: ['--color-elevation'], traceSourceKeys: ['root.color-elevation'] }),
      },
      {
        key: 'ce.fs1', raw: 'font-size: 12px', release: 'drop',
        ref: bad('font-size', '12px', 'duplicate-covered', { coveredByKey: 'ce.fs2' }),
      },
      {
        key: 'ce.fs2', raw: 'font-size: var(--elevation-size)', release: 'drop',
        ref: bad('font-size', '12px', 'duplicate-covered', {
          traceVariables: ['--elevation-size'], traceSourceKeys: ['root.elevation-size'], coveredByKey: 'ce.font',
        }),
      },
      { key: 'ce.fw', raw: 'font-weight: 600', release: 'drop', ref: bad('font-weight', '600', 'duplicate-covered', { coveredByKey: 'ce.font' }) },
      {
        key: 'ce.font',
        raw: 'font: italic 600 15px/1.25 "Noto Serif SC", "Songti SC", serif',
        ref: eff('font', 'italic normal 600 15px/1.25 noto serif sc, songti sc, serif', {
          expansions: [
            { name: 'font-style', value: 'italic' },
            { name: 'font-variant', value: 'normal' },
            { name: 'font-weight', value: '600' },
            { name: 'font-size', value: '15px' },
            { name: 'line-height', value: '1.25' },
            { name: 'font-family', value: 'noto serif sc, songti sc, serif' },
          ],
          traceSourceKeys: ['@self'],
        }),
      },
      {
        key: 'ce.radius', raw: 'border-radius: 3px',
        ref: eff('border-radius', '3px', {
          expansions: [
            { name: 'border-top-left-radius', value: '3px' },
            { name: 'border-top-right-radius', value: '3px' },
            { name: 'border-bottom-right-radius', value: '3px' },
            { name: 'border-bottom-left-radius', value: '3px' },
          ],
          traceSourceKeys: ['@self'],
        }),
      },
      { key: 'ce.shadow', raw: 'text-shadow: 0 1px 3px rgba(60, 30, 5, 0.85)', ref: eff('text-shadow', shadowValue(0, 1, 3, 0, 'rgba(60, 30, 5, 0.85)')) },
      {
        key: 'ce.padding', raw: 'padding: 1px 3px',
        ref: eff('padding', '1px 3px', {
          expansions: [
            { name: 'padding-top', value: '1px' }, { name: 'padding-right', value: '3px' },
            { name: 'padding-bottom', value: '1px' }, { name: 'padding-left', value: '3px' },
          ],
          traceSourceKeys: ['@self'],
        }),
      },
      { key: 'ce.bg', raw: 'background: rgba(255, 250, 240, 0.82)', ref: eff('background', 'rgba(255, 250, 240, 0.82)', { expansions: [{ name: 'background-color', value: 'rgba(255, 250, 240, 0.82)' }], traceSourceKeys: ['@self'] }) },
    ],
  });

  const escapeValid: Array<[string, string, RefExpect]> = [
    ['case-esc-fontsize', 'font\\-size: 14px', eff('font-size', '14px')],
    ['case-esc-color', '\\63 olor: #2b6cb0', eff('color', '#2b6cb0')],
    ['case-esc-fontweight', 'font\\2d weight: 700', eff('font-weight', '700')],
    ['case-esc-letter', 'letter\\-spacing: 0.5px', eff('letter-spacing', '0.5px')],
    ['case-esc-align', 'text\\-align: right', eff('text-align', 'right')],
    ['case-esc-lineheight', 'line\\-height: 1.6', eff('line-height', '1.6')],
    ['case-esc-margin', 'margin\\-top: 2px', eff('margin-top', '2px')],
    ['case-esc-shadow', 'text\\-shadow: 0 0 2px #000', eff('text-shadow', shadowValue(0, 0, 2, 0, '#000000'))],
    ['case-esc-custom', '--map\\-accent: #0ea5e9', eff('--map-accent', '#0ea5e9')],
    ['case-esc-family', 'font\\-family: "Noto Sans SC", sans-serif', eff('font-family', 'noto sans sc, sans-serif')],
  ];
  for (const [selector, raw, refExpect] of escapeValid) {
    rules.push({ key: selector, selector: `.${selector}`, note: '合法 CSS 转义属性名，必须还原后正常裁定', decls: [{ key: selector + '.d', raw, ref: refExpect }] });
  }

  const escapeBad: Array<[string, string, RefExpect, string, RefExpect]> = [
    ['case-escape-bad-1', 'font\\-zoom: 12px', bad('font-zoom', '12px', 'property-name-escape'), 'font-size: 12px', eff('font-size', '12px')],
    ['case-escape-bad-2', 'font-siz\\65x: 14px', bad('font-sizex', '14px', 'property-name-escape'), 'font-size: 14px', eff('font-size', '14px')],
    ['case-escape-bad-3', 'font-size\\ : 14px', bad('font-size', '14px', 'property-name-escape'), 'font-size: 14px', eff('font-size', '14px')],
    ['case-escape-bad-4', '\\66 ont\\-track: 1px', bad('font-track', '1px', 'property-name-escape'), 'letter-spacing: 1px', eff('letter-spacing', '1px')],
    ['case-escape-bad-5', 'map\\-label\\-priority: 3', bad('map-label-priority', '3', 'property-name-escape'), 'z-index: 3', eff('z-index', '3')],
    ['case-unknown-plain', 'map-label-priority: 2', bad('map-label-priority', '2', 'unknown-property'), 'z-index: 2', eff('z-index', '2')],
  ];
  for (const [selector, raw, refExpect, fixRaw, fixRef] of escapeBad) {
    rules.push({
      key: selector, selector: `.${selector}`, note: '转义后仍无法归并到契约属性（或普通未知属性）',
      decls: [{ key: selector + '.d', raw, ref: refExpect, release: 'fix', fixRaw, fixRef }],
    });
  }

  rules.push({
    key: 'case-var-defined', selector: '.case-var-defined', note: '变量已定义，使用定义值',
    decls: [{ key: 'vd.d', raw: 'font-size: var(--label-size)', ref: eff('font-size', '13px', { traceVariables: ['--label-size'], traceSourceKeys: ['root.label-size'] }) }],
  });
  rules.push({
    key: 'case-var-fallback-used', selector: '.case-var-fallback-used', note: '变量未定义，使用回退字体族',
    decls: [{
      key: 'vfu.d', raw: 'font-family: var(--case-missing-family, "Noto Sans SC", sans-serif)', release: 'fix',
      ref: eff('font-family', 'noto sans sc, sans-serif', { traceVariables: ['--case-missing-family'], traceSourceKeys: ['@self'] }),
      fixRaw: 'font-family: var(--case-missing-family, "Noto Sans SC", sans-serif)',
      fixRef: eff('font-family', 'noto sans sc, sans-serif', { traceVariables: ['--case-missing-family'], traceSourceKeys: ['@self'] }),
    }],
  });
  rules.push({
    key: 'case-var-fallback-color', selector: '.case-var-fallback-color', note: '变量未定义，使用回退颜色',
    decls: [{
      key: 'vfc.d', raw: 'color: var(--case-missing-color, #2e7d32)', release: 'fix',
      ref: eff('color', '#2e7d32', { traceVariables: ['--case-missing-color'], traceSourceKeys: ['@self'] }),
      fixRaw: 'color: var(--case-missing-color, #2e7d32)',
      fixRef: eff('color', '#2e7d32', { traceVariables: ['--case-missing-color'], traceSourceKeys: ['@self'] }),
    }],
  });
  rules.push({
    key: 'case-var-defined-fallback', selector: '.case-var-defined-fallback', note: '变量已定义时回退不生效',
    decls: [{ key: 'vdf.d', raw: 'font-size: var(--dense-size, 99px)', ref: eff('font-size', '11px', { traceVariables: ['--dense-size'], traceSourceKeys: ['root.dense-size'] }) }],
  });
  rules.push({
    key: 'case-var-nested-chain', selector: '.case-var-nested-chain', note: '自定义属性链式替换',
    decls: [{
      key: 'vnc.d', raw: 'text-shadow: 0 1px 2px var(--halo-color-chain)',
      ref: eff('text-shadow', shadowValue(0, 1, 2, 0, 'rgba(255, 255, 255, 0.9)'), {
        traceVariables: ['--halo', '--halo-color-chain'], traceSourceKeys: ['root.halo', 'root.halo-chain'],
      }),
    }],
  });

  const missingVars: Array<[string, string, string, RefExpect]> = [
    ['case-var-missing-1', 'font-size: var(--undefined-size)', 'font-size: var(--undefined-size, 12px)', eff('font-size', '12px', { traceVariables: ['--undefined-size'], traceSourceKeys: ['@self'] })],
    ['case-var-missing-2', 'color: var(--missing-ink)', 'color: var(--missing-ink, #374151)', eff('color', '#374151', { traceVariables: ['--missing-ink'], traceSourceKeys: ['@self'] })],
    ['case-var-missing-3', 'font-family: var(--missing-font)', 'font-family: var(--missing-font, "Noto Sans SC", sans-serif)', eff('font-family', 'noto sans sc, sans-serif', { traceVariables: ['--missing-font'], traceSourceKeys: ['@self'] })],
  ];
  for (const [selector, raw, fixRaw, fixRef] of missingVars) {
    rules.push({
      key: selector, selector: `.${selector}`, note: '变量无定义且无回退：变量回退缺失',
      decls: [
        { key: selector + '.d', raw, ref: bad(raw.split(':')[0].trim(), null, 'var-fallback-missing'), release: 'fix', fixRaw, fixRef },
      ],
    });
  }

  rules.push({
    key: 'case-var-chain-scope', selector: '.case-var-chain-scope', note: '同规则内自定义属性链',
    decls: [
      { key: 'chain.b', raw: '--chain-b: 10px', ref: eff('--chain-b', '10px') },
      { key: 'chain.a', raw: '--chain-a: var(--chain-b)', ref: eff('--chain-a', '10px', { traceVariables: ['--chain-b'], traceSourceKeys: ['chain.b'] }) },
      {
        key: 'chain.use', raw: 'font-size: var(--chain-a)',
        ref: eff('font-size', '10px', { traceVariables: ['--chain-a', '--chain-b'], traceSourceKeys: ['chain.a', 'chain.b'] }),
      },
    ],
  });
  rules.push({
    key: 'case-var-chain-missing', selector: '.case-var-chain-missing', note: '链中变量缺失且无回退',
    decls: [
      {
        key: 'chain.c', raw: '--chain-c: var(--chain-d)', release: 'fix',
        ref: bad('--chain-c', null, 'var-fallback-missing'),
        fixRaw: '--chain-c: 10px', fixRef: eff('--chain-c', '10px'),
      },
      {
        key: 'chain.cuse', raw: 'font-size: var(--chain-c)', release: 'fix',
        ref: bad('font-size', null, 'var-fallback-missing'),
        fixRaw: 'font-size: var(--chain-c)',
        fixRef: eff('font-size', '10px', { traceVariables: ['--chain-c'], traceSourceKeys: ['chain.c'] }),
      },
    ],
  });

  const unitCases: Array<[string, string, FailureCode, string | null, string, RefExpect]> = [
    ['case-unit-illegal-1', 'font-size: 14ptx', 'unit-out-of-range', null, 'font-size: 14px', eff('font-size', '14px')],
    ['case-unit-illegal-2', 'letter-spacing: 10m', 'unit-out-of-range', null, 'letter-spacing: 1px', eff('letter-spacing', '1px')],
    ['case-unit-illegal-3', 'border-width: 2pxx', 'unit-out-of-range', null, 'border: 2px solid #334155', eff('border', '2px solid #334155', { expansions: [
      { name: 'border-top-width', value: '2px' }, { name: 'border-top-style', value: 'solid' }, { name: 'border-top-color', value: '#334155' },
      { name: 'border-right-width', value: '2px' }, { name: 'border-right-style', value: 'solid' }, { name: 'border-right-color', value: '#334155' },
      { name: 'border-bottom-width', value: '2px' }, { name: 'border-bottom-style', value: 'solid' }, { name: 'border-bottom-color', value: '#334155' },
      { name: 'border-left-width', value: '2px' }, { name: 'border-left-style', value: 'solid' }, { name: 'border-left-color', value: '#334155' }], traceSourceKeys: ['@self'] })],
    ['case-unit-illegal-4', 'color: #gg0011', 'invalid-value', null, 'color: #123456', eff('color', '#123456')],
    ['case-range-font-max', 'font-size: 200px', 'unit-out-of-range', null, 'font-size: 18px', eff('font-size', '18px')],
    ['case-range-font-min', 'font-size: 2px', 'unit-out-of-range', null, 'font-size: 7px', eff('font-size', '7px')],
    ['case-range-opacity', 'opacity: 1.6', 'unit-out-of-range', null, 'opacity: 0.9', eff('opacity', '0.9')],
    ['case-range-letter', 'letter-spacing: 50px', 'unit-out-of-range', null, 'letter-spacing: 2px', eff('letter-spacing', '2px')],
    ['case-range-border', 'border-width: 99px', 'unit-out-of-range', null, 'border: 4px solid #7c3f06', eff('border', '4px solid #7c3f06', { expansions: [
      { name: 'border-top-width', value: '4px' }, { name: 'border-top-style', value: 'solid' }, { name: 'border-top-color', value: '#7c3f06' },
      { name: 'border-right-width', value: '4px' }, { name: 'border-right-style', value: 'solid' }, { name: 'border-right-color', value: '#7c3f06' },
      { name: 'border-bottom-width', value: '4px' }, { name: 'border-bottom-style', value: 'solid' }, { name: 'border-bottom-color', value: '#7c3f06' },
      { name: 'border-left-width', value: '4px' }, { name: 'border-left-style', value: 'solid' }, { name: 'border-left-color', value: '#7c3f06' }], traceSourceKeys: ['@self'] })],
    ['case-range-lineheight', 'line-height: 20', 'unit-out-of-range', null, 'line-height: 1.5', eff('line-height', '1.5')],
    ['case-range-margin-neg', 'margin-top: -200px', 'unit-out-of-range', null, 'margin-top: -4px', eff('margin-top', '-4px')],
    ['case-illegal-color-word', 'color: not-a-color', 'invalid-value', null, 'color: #222222', eff('color', '#222222')],
    ['case-illegal-keyword', 'text-align: middle', 'unit-out-of-range', null, 'text-align: center', eff('text-align', 'center')],
    ['case-bad-shadow', 'text-shadow: red', 'invalid-value', null, 'text-shadow: 0 1px 2px rgba(0, 0, 0, 0.5)', eff('text-shadow', shadowValue(0, 1, 2, 0, 'rgba(0, 0, 0, 0.5)'))],
    ['case-bad-transform', 'transform: frobnicate(10px)', 'invalid-value', null, 'transform: rotate(8deg)', eff('transform', 'rotate(8deg)')],
  ];
  for (const [selector, raw, reason, , fixRaw, fixRef] of unitCases) {
    const expectedName = raw.split(':')[0].trim().replace(/\\/g, '');
    rules.push({
      key: selector, selector: `.${selector}`, note: '非法单位 / 越界 / 非法取值',
      decls: [{ key: selector + '.d', raw, ref: bad(expectedName, null, reason), release: 'fix', fixRaw, fixRef }],
    });
  }

  const boundaryLegal: Array<[string, string, RefExpect]> = [
    ['case-boundary-font-min', 'font-size: 6px', eff('font-size', '6px')],
    ['case-boundary-font-max', 'font-size: 72px', eff('font-size', '72px')],
    ['case-boundary-opacity-0', 'opacity: 0', eff('opacity', '0')],
    ['case-boundary-opacity-1', 'opacity: 1', eff('opacity', '1')],
    ['case-boundary-letter-neg', 'letter-spacing: -10px', eff('letter-spacing', '-10px')],
    ['case-boundary-lineheight-max', 'line-height: 10', eff('line-height', '10')],
  ];
  for (const [selector, raw, refExpect] of boundaryLegal) {
    rules.push({ key: selector, selector: `.${selector}`, note: '区间边界合法值，不得误判', decls: [{ key: selector + '.d', raw, ref: refExpect }] });
  }

  rules.push({
    key: 'case-empty-1', selector: '.case-empty-1', note: '空值声明',
    decls: [{ key: 'empty1.d', raw: 'color:', ref: bad('color', null, 'empty-value'), release: 'fix', fixRaw: 'color: #0f172a', fixRef: eff('color', '#0f172a') }],
  });
  rules.push({
    key: 'case-empty-2', selector: '.case-empty-2', note: '仅空白取值',
    decls: [{ key: 'empty2.d', raw: 'font-size:   ', ref: bad('font-size', null, 'empty-value'), release: 'fix', fixRaw: 'font-size: 12px', fixRef: eff('font-size', '12px') }],
  });
  rules.push({
    key: 'case-missing-colon', selector: '.case-missing-colon', note: '缺少冒号的残缺声明',
    decls: [{ key: 'misscolon.d', raw: 'font-size 14px', ref: bad('', null, 'syntax-error'), release: 'fix', fixRaw: 'font-size: 14px', fixRef: eff('font-size', '14px') }],
  });

  const labelRules: RuleSpec[] = [
    {
      key: 'label-peak', selector: '.label-peak', note: '山峰注记重复颜色与字号',
      decls: [
        { key: 'pk.c1', raw: 'color: #5b3a1e', ref: bad('color', '#5b3a1e', 'duplicate-covered', { coveredByKey: 'pk.c3' }), release: 'drop' },
        { key: 'pk.c2', raw: 'color: var(--color-elevation)', ref: bad('color', '#7a4a1e', 'duplicate-covered', { traceVariables: ['--color-elevation'], traceSourceKeys: ['root.color-elevation'], coveredByKey: 'pk.c3' }), release: 'drop' },
        { key: 'pk.c3', raw: 'color: #8b5a2b', ref: eff('color', '#8b5a2b') },
        { key: 'pk.fs1', raw: 'font-size: 14px', ref: bad('font-size', '14px', 'duplicate-covered', { coveredByKey: 'pk.fs2' }), release: 'drop' },
        { key: 'pk.fs2', raw: 'font-size: 15px', ref: eff('font-size', '15px') },
        { key: 'pk.fw', raw: 'font-weight: 700', ref: eff('font-weight', '700') },
        { key: 'pk.shadow', raw: 'text-shadow: 0 1px 2px rgba(0, 0, 0, 0.6)', ref: eff('text-shadow', shadowValue(0, 1, 2, 0, 'rgba(0, 0, 0, 0.6)')) },
        { key: 'pk.margin', raw: 'margin: 0 2px', ref: eff('margin', '0px 2px', { expansions: [
          { name: 'margin-top', value: '0px' }, { name: 'margin-right', value: '2px' },
          { name: 'margin-bottom', value: '0px' }, { name: 'margin-left', value: '2px' }], traceSourceKeys: ['@self'] }) },
      ],
    },
    {
      key: 'label-village', selector: '.label-village', note: '居民点注记',
      decls: [
        { key: 'vl.fs1', raw: 'font-size: 12px', ref: bad('font-size', '12px', 'duplicate-covered', { coveredByKey: 'vl.fs2' }), release: 'drop' },
        { key: 'vl.fs2', raw: 'font-size: 12.5px', ref: eff('font-size', '12.5px') },
        { key: 'vl.color', raw: 'color: var(--color-village)', ref: eff('color', '#334155', { traceVariables: ['--color-village'], traceSourceKeys: ['root.color-village'] }) },
        { key: 'vl.bg', raw: 'background: rgba(255, 255, 255, 0.8)', ref: eff('background', 'rgba(255, 255, 255, 0.8)', { expansions: [{ name: 'background-color', value: 'rgba(255, 255, 255, 0.8)' }], traceSourceKeys: ['@self'] }) },
        { key: 'vl.padding', raw: 'padding: 1px 4px', ref: eff('padding', '1px 4px', { expansions: [
          { name: 'padding-top', value: '1px' }, { name: 'padding-right', value: '4px' },
          { name: 'padding-bottom', value: '1px' }, { name: 'padding-left', value: '4px' }], traceSourceKeys: ['@self'] }) },
        { key: 'vl.radius', raw: 'border-radius: 2px', ref: eff('border-radius', '2px', { expansions: [
          { name: 'border-top-left-radius', value: '2px' }, { name: 'border-top-right-radius', value: '2px' },
          { name: 'border-bottom-right-radius', value: '2px' }, { name: 'border-bottom-left-radius', value: '2px' }], traceSourceKeys: ['@self'] }) },
      ],
    },
    {
      key: 'label-river', selector: '.label-river', note: '水系注记',
      decls: [
        { key: 'rv.color', raw: 'color: var(--color-water)', ref: eff('color', '#1d6fa5', { traceVariables: ['--color-water'], traceSourceKeys: ['root.color-water'] }) },
        { key: 'rv.style', raw: 'font-style: italic', ref: eff('font-style', 'italic') },
        { key: 'rv.deco', raw: 'text-decoration: underline', ref: eff('text-decoration', 'underline', { expansions: [{ name: 'text-decoration-line', value: 'underline' }], traceSourceKeys: ['@self'] }) },
        { key: 'rv.shadow', raw: 'text-shadow: 0 0 3px rgba(255, 255, 255, 0.9)', ref: eff('text-shadow', shadowValue(0, 0, 3, 0, 'rgba(255, 255, 255, 0.9)')) },
        { key: 'rv.spacing', raw: 'letter-spacing: 0.3px', ref: eff('letter-spacing', '0.3px') },
        { key: 'rv.fs1', raw: 'font-size: 11px', ref: bad('font-size', '11px', 'duplicate-covered', { coveredByKey: 'rv.fs2' }), release: 'drop' },
        { key: 'rv.fs2', raw: 'font-size: 11px', ref: eff('font-size', '11px') },
      ],
    },
    {
      key: 'label-road', selector: '.label-road', note: '道路注记：旋转与非法单位夹在重复链中',
      decls: [
        { key: 'rd.color', raw: 'color: var(--color-road)', ref: eff('color', '#b06a2c', { traceVariables: ['--color-road'], traceSourceKeys: ['root.color-road'] }) },
        { key: 'rd.weight', raw: 'font-weight: 600', ref: eff('font-weight', '600') },
        { key: 'rd.transform', raw: 'transform: rotate(-12deg)', ref: eff('transform', 'rotate(-12deg)') },
        { key: 'rd.shadow', raw: 'text-shadow: 0 1px 1px rgba(255, 255, 255, 0.85)', ref: eff('text-shadow', shadowValue(0, 1, 1, 0, 'rgba(255, 255, 255, 0.85)')) },
        { key: 'rd.nowrap', raw: 'white-space: nowrap', ref: eff('white-space', 'nowrap') },
        { key: 'rd.fs1', raw: 'font-size: 12px', ref: bad('font-size', '12px', 'duplicate-covered', { coveredByKey: 'rd.fs2' }), release: 'drop' },
        { key: 'rd.fs-bad', raw: 'font-size: 12bad', ref: bad('font-size', null, 'unit-out-of-range'), release: 'drop' },
        { key: 'rd.fs2', raw: 'font-size: 13px', ref: eff('font-size', '13px') },
      ],
    },
    {
      key: 'label-rescue', selector: '.label-rescue', note: '救援点注记',
      decls: [
        { key: 'rs.color', raw: 'color: var(--color-rescue)', ref: eff('color', '#c0392b', { traceVariables: ['--color-rescue'], traceSourceKeys: ['root.color-rescue'] }) },
        { key: 'rs.weight', raw: 'font-weight: 700', ref: eff('font-weight', '700') },
        { key: 'rs.shadow', raw: 'text-shadow: 0 0 4px rgba(255, 255, 255, 0.95)', ref: eff('text-shadow', shadowValue(0, 0, 4, 0, 'rgba(255, 255, 255, 0.95)')) },
        { key: 'rs.border', raw: 'border: 1px solid #c0392b', ref: eff('border', '1px solid #c0392b', { expansions: [
          { name: 'border-top-width', value: '1px' }, { name: 'border-top-style', value: 'solid' }, { name: 'border-top-color', value: '#c0392b' },
          { name: 'border-right-width', value: '1px' }, { name: 'border-right-style', value: 'solid' }, { name: 'border-right-color', value: '#c0392b' },
          { name: 'border-bottom-width', value: '1px' }, { name: 'border-bottom-style', value: 'solid' }, { name: 'border-bottom-color', value: '#c0392b' },
          { name: 'border-left-width', value: '1px' }, { name: 'border-left-style', value: 'solid' }, { name: 'border-left-color', value: '#c0392b' }], traceSourceKeys: ['@self'] }) },
        { key: 'rs.padding', raw: 'padding: 2px 5px', ref: eff('padding', '2px 5px', { expansions: [
          { name: 'padding-top', value: '2px' }, { name: 'padding-right', value: '5px' },
          { name: 'padding-bottom', value: '2px' }, { name: 'padding-left', value: '5px' }], traceSourceKeys: ['@self'] }) },
        { key: 'rs.radius', raw: 'border-radius: 3px', ref: eff('border-radius', '3px', { expansions: [
          { name: 'border-top-left-radius', value: '3px' }, { name: 'border-top-right-radius', value: '3px' },
          { name: 'border-bottom-right-radius', value: '3px' }, { name: 'border-bottom-left-radius', value: '3px' }], traceSourceKeys: ['@self'] }) },
        { key: 'rs.op1', raw: 'opacity: 0.9', ref: bad('opacity', '0.9', 'duplicate-covered', { coveredByKey: 'rs.op2' }), release: 'drop' },
        { key: 'rs.op2', raw: 'opacity: 1', ref: eff('opacity', '1') },
      ],
    },
    {
      key: 'label-contour', selector: '.label-contour', note: '等高线注记',
      decls: [
        { key: 'ct.color', raw: 'color: #8a6d3b', ref: eff('color', '#8a6d3b') },
        { key: 'ct.fs', raw: 'font-size: 10px', release: 'drop', ref: bad('font-size', '10px', 'duplicate-covered', { coveredByKey: 'ct.fs2' }) },
        { key: 'ct.family', raw: 'font-family: var(--map-serif-family)', ref: eff('font-family', 'noto serif sc, songti sc, serif', { traceVariables: ['--map-serif-family'], traceSourceKeys: ['root.serif-family'] }) },
        { key: 'ct.spacing', raw: 'letter-spacing: 0.8px', ref: eff('letter-spacing', '0.8px') },
        { key: 'ct.shadow', raw: 'text-shadow: 0 0 2px #fff', ref: eff('text-shadow', shadowValue(0, 0, 2, 0, '#ffffff')) },
        { key: 'ct.fs1', raw: 'font-size: 10px', ref: bad('font-size', '10px', 'duplicate-covered', { coveredByKey: 'ct.fs2' }), release: 'drop' },
        { key: 'ct.fs2', raw: 'font-size: 10px', ref: eff('font-size', '10px') },
      ],
    },
    {
      key: 'label-spot', selector: '.label-spot', note: '高程点注记',
      decls: [
        { key: 'sp.color', raw: 'color: #111827', ref: eff('color', '#111827') },
        { key: 'sp.fs', raw: 'font-size: 11px', ref: eff('font-size', '11px') },
        { key: 'sp.weight', raw: 'font-weight: 700', ref: eff('font-weight', '700') },
        { key: 'sp.shadow', raw: 'text-shadow: 0 1px 2px rgba(255, 255, 255, 0.9)', ref: eff('text-shadow', shadowValue(0, 1, 2, 0, 'rgba(255, 255, 255, 0.9)')) },
        { key: 'sp.margin', raw: 'margin: 0', ref: eff('margin', '0px', { expansions: [
          { name: 'margin-top', value: '0px' }, { name: 'margin-right', value: '0px' },
          { name: 'margin-bottom', value: '0px' }, { name: 'margin-left', value: '0px' }], traceSourceKeys: ['@self'] }) },
      ],
    },
    {
      key: 'village-major', selector: '.label-village.major', note: '重点居民点复合选择器',
      decls: [
        { key: 'vm.fs', raw: 'font-size: 13px', ref: eff('font-size', '13px') },
        { key: 'vm.weight', raw: 'font-weight: 700', ref: eff('font-weight', '700') },
        { key: 'vm.color', raw: 'color: #1e293b', ref: eff('color', '#1e293b') },
      ],
    },
    {
      key: 'elevation-major', selector: '#map .label-elevation.major', note: '地图容器内重点高程注记，ID 级层叠',
      decls: [
        { key: 'em.fs', raw: 'font-size: 16px', ref: eff('font-size', '16px') },
        { key: 'em.weight', raw: 'font-weight: 700', ref: eff('font-weight', '700') },
        { key: 'em.color', raw: 'color: #6b3f16', ref: eff('color', '#6b3f16') },
        { key: 'em.shadow', raw: 'text-shadow: 0 2px 3px rgba(255, 255, 255, 0.95)', ref: eff('text-shadow', shadowValue(0, 2, 3, 0, 'rgba(255, 255, 255, 0.95)')) },
      ],
    },
    {
      key: 'rescue-attr', selector: '[data-kind="rescue"]', note: '属性选择器救援注记',
      decls: [
        { key: 'ra.color', raw: 'color: #e74c3c', ref: eff('color', '#e74c3c') },
        { key: 'ra.weight', raw: 'font-weight: 700', ref: eff('font-weight', '700') },
      ],
    },
    {
      key: 'map-canvas', selector: '.map-canvas', note: '地图画布容器',
      decls: [
        { key: 'mc.family', raw: 'font-family: var(--map-font-family)', ref: eff('font-family', 'noto sans sc, noto sans cjk sc, sans-serif', { traceVariables: ['--map-font-family'], traceSourceKeys: ['root.map-font-family'] }) },
        { key: 'mc.fs', raw: 'font-size: 16px', ref: eff('font-size', '16px') },
      ],
    },
  ];

  const simpleKinds: Array<[string, string, Array<[string, string, string]>]> = [
    ['label-lake', '.label-lake', [['color', '#1565c0', '#1565c0'], ['font-style', 'italic', 'italic'], ['text-shadow', '0 0 3px rgba(255,255,255,0.9)', shadowValue(0, 0, 3, 0, 'rgba(255, 255, 255, 0.9)')]]],
    ['label-bridge', '.label-bridge', [['color', '#6d4c41', '#6d4c41'], ['font-weight', '600', '600'], ['border-bottom', '1px dashed #6d4c41', '1px dashed #6d4c41']]],
    ['label-pass', '.label-pass', [['color', '#4e342e', '#4e342e'], ['font-weight', '700', '700'], ['letter-spacing', '1px', '1px']]],
    ['label-snow', '.label-snow', [['color', '#0277bd', '#0277bd'], ['font-style', 'italic', 'italic'], ['text-shadow', '0 1px 2px #ffffff', shadowValue(0, 1, 2, 0, '#ffffff')]]],
    ['label-cliff', '.label-cliff', [['color', '#3e2723', '#3e2723'], ['font-weight', '700', '700'], ['text-shadow', '0 1px 1px rgba(255,255,255,0.8)', shadowValue(0, 1, 1, 0, 'rgba(255, 255, 255, 0.8)')]]],
    ['label-forest', '.label-forest', [['color', '#2e7d32', '#2e7d32'], ['font-size', '12px', '12px'], ['letter-spacing', '0.4px', '0.4px']]],
    ['label-glacier', '.label-glacier', [['color', '#00838f', '#00838f'], ['font-style', 'italic', 'italic'], ['text-shadow', '0 0 4px rgba(255,255,255,0.9)', shadowValue(0, 0, 4, 0, 'rgba(255, 255, 255, 0.9)')]]],
    ['label-boundary', '.label-boundary', [['color', '#b71c1c', '#b71c1c'], ['font-weight', '600', '600'], ['text-transform', 'uppercase', 'uppercase']]],
  ];
  for (const [key, selector, decls] of simpleKinds) {
    rules.push({
      key, selector, note: `${key} 专题注记`,
      decls: decls.map(([prop, value, canonical]) => {
        if (prop === 'border-bottom') {
          return { key: `${key}.bb`, raw: `border-bottom: ${value}`, ref: eff('border-bottom', canonical, { expansions: [
            { name: 'border-bottom-width', value: '1px' }, { name: 'border-bottom-style', value: 'dashed' }, { name: 'border-bottom-color', value: '#6d4c41' }], traceSourceKeys: ['@self'] }) };
        }
        if (prop === 'text-shadow') return { key: `${key}.ts`, raw: `text-shadow: ${value}`, ref: eff('text-shadow', canonical) };
        return { key: `${key}.${prop}`, raw: `${prop}: ${value}`, ref: eff(prop, canonical) };
      }),
    });
  }

  rules.push(...labelRules);
  return rules;
}

interface BulkTemplate {
  prop: string;
  sample: (rng: () => number) => string;
}

const BULK_PROP_TEMPLATES: BulkTemplate[] = [
  { prop: 'font-size', sample: (r) => `${8 + Math.floor(r() * 13)}px` },
  { prop: 'color', sample: (r) => ['#1f2a37', '#334155', '#475569', '#7a4a1e', '#1d6fa5', '#2e7d32', '#b06a2c', '#9a3412'][Math.floor(r() * 8)] },
  { prop: 'font-weight', sample: (r) => ['400', '500', '600', '700'][Math.floor(r() * 4)] },
  { prop: 'font-style', sample: (r) => (r() < 0.25 ? 'italic' : 'normal') },
  { prop: 'text-align', sample: (r) => ['left', 'center', 'right'][Math.floor(r() * 3)] },
  { prop: 'white-space', sample: (r) => (r() < 0.8 ? 'nowrap' : 'normal') },
  { prop: 'letter-spacing', sample: (r) => `${-1 + Math.floor(r() * 5)}px` },
  { prop: 'line-height', sample: (r) => ['1.2', '1.3', '1.4', '1.5', '1.6'][Math.floor(r() * 5)] },
  { prop: 'opacity', sample: (r) => ['0.75', '0.85', '0.9', '0.95', '1'][Math.floor(r() * 5)] },
  { prop: 'margin-top', sample: (r) => `${Math.floor(r() * 9)}px` },
  { prop: 'padding', sample: (r) => `${1 + Math.floor(r() * 3)}px ${2 + Math.floor(r() * 5)}px` },
  { prop: 'border-radius', sample: (r) => `${1 + Math.floor(r() * 5)}px` },
  { prop: 'background-color', sample: (r) => ['#ffffff', '#f8fafc', '#eef2f7', '#fdf6e3'][Math.floor(r() * 4)] },
  { prop: 'pointer-events', sample: (r) => (r() < 0.9 ? 'none' : 'auto') },
  { prop: 'z-index', sample: (r) => `${Math.floor(r() * 20)}` },
];

function buildBulkRules(count: number, seed: number, selectorPrefix: string, uncoveredEvery = 97): RuleSpec[] {
  const rng = mulberry32(seed);
  const rules: RuleSpec[] = [];
  const decls: DeclSpec[] = [];
  for (let i = 0; i < count; i += 1) {
    const templateIndex = i % BULK_PROP_TEMPLATES.length;
    const template = BULK_PROP_TEMPLATES[templateIndex];
    const canonicalValue = template.sample(rng);
    const uncovered = i > 0 && i % uncoveredEvery === 0 && decls.filter((d) => d.uncovered).length < 12;
    const refExpect: RefExpect = {
      name: template.prop,
      value: canonicalValue,
      status: 'effective',
      reasonCode: null,
    };
    if (template.prop === 'padding') {
      const [vertical, horizontal] = canonicalValue.split(' ');
      refExpect.expansions = [
        { name: 'padding-top', value: vertical }, { name: 'padding-right', value: horizontal },
        { name: 'padding-bottom', value: vertical }, { name: 'padding-left', value: horizontal },
      ];
      refExpect.traceSourceKeys = ['@self'];
    }
    if (template.prop === 'border-radius') {
      refExpect.expansions = [
        { name: 'border-top-left-radius', value: canonicalValue }, { name: 'border-top-right-radius', value: canonicalValue },
        { name: 'border-bottom-right-radius', value: canonicalValue }, { name: 'border-bottom-left-radius', value: canonicalValue },
      ];
      refExpect.traceSourceKeys = ['@self'];
    }
    decls.push({ key: `${selectorPrefix}.b${i + 1}`, raw: `${template.prop}: ${canonicalValue}`, ref: refExpect, uncovered });
  }
  const perRule = 5;
  for (let offset = 0; offset < decls.length; offset += perRule) {
    const chunk = decls.slice(offset, offset + perRule);
    const propNames = new Set(chunk.map((decl) => decl.ref?.name));
    if (propNames.size !== chunk.length) {
      throw new Error('bulk rule contains duplicate properties');
    }
    rules.push({
      key: `${selectorPrefix}.rule${Math.floor(offset / perRule) + 1}`,
      selector: `.${selectorPrefix}-rule-${Math.floor(offset / perRule) + 1}`,
      note: '批量常规注记声明',
      decls: chunk,
    });
  }
  return rules;
}

export interface BuiltSheet {
  rules: RuleSpec[];
  css: string;
  flat: DeclSpec[];
}

export function serializeSheet(rules: RuleSpec[]): string {
  return rules.map((rule) => {
    const body = rule.decls.map((decl) => `  ${decl.raw};`).join('\n');
    return `/* ${rule.key} · ${rule.note} */\n${rule.selector} {\n${body}\n}`;
  }).join('\n\n') + '\n';
}

export function buildBaseSheet(): BuiltSheet {
  const curated = buildCuratedRules();
  const curatedCount = curated.reduce((sum, rule) => sum + rule.decls.length, 0);
  const bulk = buildBulkRules(1200 - curatedCount, 20261211, 'bulk');
  const rules = [...curated, ...bulk];
  const flat = rules.flatMap((rule) => rule.decls);
  return { rules, css: serializeSheet(rules), flat };
}

export function buildReleaseSheet(base: BuiltSheet): BuiltSheet {
  const rules: RuleSpec[] = [];
  for (const rule of base.rules) {
    const decls: DeclSpec[] = [];
    for (const decl of rule.decls) {
      if (decl.release === 'drop') continue;
      if (decl.release === 'fix' && decl.fixRaw && decl.fixRef) {
        decls.push({ key: decl.key ?? 'd', raw: decl.fixRaw, ref: decl.fixRef });
      } else {
        decls.push(decl);
      }
    }
    if (decls.length > 0) rules.push({ ...rule, decls });
  }
  const flat = rules.flatMap((rule) => rule.decls);
  return { rules, css: serializeSheet(rules), flat };
}

export function buildTripleBatch(): { batch: StyleBatchFile; css: string; count: number } {
  const curated = buildCuratedRules();
  const curatedCount = curated.reduce((sum, rule) => sum + rule.decls.length, 0);
  const bulk = buildBulkRules(3600 - curatedCount, 20261212, 'triple-bulk', 100000);
  const rules = [...curated, ...bulk];
  const css = serializeSheet(rules);
  const parsed = parseStylesheet(css);
  const entries: DeclarationEntryInput[] = parsed.declarations.map((declaration, index) => ({
    id: `D${String(index + 1).padStart(4, '0')}`,
    selector: declaration.selector,
    text: declaration.text,
    line: declaration.position.line,
    column: declaration.position.column,
    offset: declaration.position.offset,
    endOffset: declaration.position.endOffset,
  }));
  const batch: StyleBatchFile = {
    schema: 'map-label-style-batch-v1',
    batchId: 'MB-MAP-LABELS-TRIPLE-3600',
    sheetId: 'SHEET-MAP-LABELS-RC1-TRIPLE',
    version: '2026.12.11-triple',
    title: '地形图注记样式声明批次（三倍规模负载）',
    sourceFile: 'sheets/style-sheet-triple.css',
    sourceSha256: sha256(css),
    baseFontSizePx: 16,
    entries,
  };
  return { batch, css, count: entries.length };
}

export function sha256(text: string): string {
  return createHash('sha256').update(text, 'utf8').digest('hex');
}

function buildBatchFromCss(meta: Omit<StyleBatchFile, 'schema' | 'entries' | 'sourceSha256'>, css: string): StyleBatchFile {
  const parsed = parseStylesheet(css);
  const entries: DeclarationEntryInput[] = parsed.declarations.map((declaration, index) => ({
    id: `D${String(index + 1).padStart(4, '0')}`,
    selector: declaration.selector,
    text: declaration.text,
    line: declaration.position.line,
    column: declaration.position.column,
    offset: declaration.position.offset,
    endOffset: declaration.position.endOffset,
  }));
  return {
    schema: 'map-label-style-batch-v1',
    ...meta,
    sourceSha256: sha256(css),
    entries,
  };
}

function buildReference(batch: StyleBatchFile, sheet: BuiltSheet): StyleReferenceFile {
  const idByKey = new Map<string, string>();
  sheet.flat.forEach((decl, index) => {
    if (decl.key) idByKey.set(decl.key, batch.entries[index]?.id ?? `D${index + 1}`);
  });
  const records: ReferenceRecord[] = [];
  sheet.flat.forEach((decl, index) => {
    if (!decl.ref || decl.uncovered) return;
    const id = batch.entries[index]?.id ?? `D${String(index + 1).padStart(4, '0')}`;
    const resolveKey = (key: string): string => (key === '@self' ? id : idByKey.get(key) ?? key);
    const ref = decl.ref;
    const record: ReferenceRecord = {
      id,
      selector: batch.entries[index]?.selector ?? '',
      name: ref.name,
      value: ref.value,
      status: ref.status,
      reasonCode: ref.reasonCode ?? null,
    };
    if (ref.expansions) record.expansions = ref.expansions;
    if (ref.traceVariables) record.traceVariables = ref.traceVariables;
    if (ref.traceSourceKeys) record.traceSourceIds = ref.traceSourceKeys.map(resolveKey).sort();
    if (ref.coveredByKey) record.coveredBy = resolveKey(ref.coveredByKey);
    records.push(record);
  });
  return {
    schema: 'map-label-style-reference-v1',
    batchId: batch.batchId,
    sheetId: batch.sheetId,
    version: batch.version,
    title: `${batch.title} · 独立归一参照`,
    records,
  };
}

function writeJson(path: string, value: unknown): void {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`, 'utf8');
}

function writeText(path: string, value: string): void {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, value, 'utf8');
}

export interface GeneratedManifest {
  generatedAt: string;
  base: { batch: string; reference: string; sheet: string; sha256: string; declarations: number; referenceRecords: number; uncovered: number };
  release: { batch: string; reference: string; sheet: string; sha256: string; declarations: number; referenceRecords: number };
  triple: { batch: string; sheet: string; sha256: string; declarations: number };
  edge: string[];
  preview: { sparse: number; dense: number };
}

export function generateCorpusArtifacts(root: string): GeneratedManifest {
  const corpusDir = resolve(root, 'corpus');

  const baseSheet = buildBaseSheet();
  const baseCssPath = resolve(corpusDir, 'sheets/style-sheet-base.css');
  writeText(baseCssPath, baseSheet.css);
  const baseBatch = buildBatchFromCss({
    batchId: 'MB-MAP-LABELS-BASE-1200',
    sheetId: 'SHEET-MAP-LABELS-RC1',
    version: '2026.12.11-rc1',
    title: '山岳救援队地形图注记样式声明批次（野外平板待下发版）',
    sourceFile: 'sheets/style-sheet-base.css',
    baseFontSizePx: 16,
  }, baseSheet.css);
  writeJson(resolve(corpusDir, 'batches/style-batch-base.json'), baseBatch);
  const baseReference = buildReference(baseBatch, baseSheet);
  writeJson(resolve(corpusDir, 'references/style-reference-base.json'), baseReference);

  const releaseSheet = buildReleaseSheet(baseSheet);
  const releaseCssPath = resolve(corpusDir, 'sheets/style-sheet-release.css');
  writeText(releaseCssPath, releaseSheet.css);
  const releaseBatch = buildBatchFromCss({
    batchId: 'MB-MAP-LABELS-RELEASE',
    sheetId: 'SHEET-MAP-LABELS-RELEASE',
    version: '2026.12.11-release',
    title: '山岳救援队地形图注记样式声明批次（按裁定条目修订后的下发版）',
    sourceFile: 'sheets/style-sheet-release.css',
    baseFontSizePx: 16,
  }, releaseSheet.css);
  writeJson(resolve(corpusDir, 'batches/style-batch-release.json'), releaseBatch);
  const releaseReference = buildReference(releaseBatch, releaseSheet);
  writeJson(resolve(corpusDir, 'references/style-reference-release.json'), releaseReference);

  const triple = buildTripleBatch();
  writeText(resolve(corpusDir, 'sheets/style-sheet-triple.css'), triple.css);
  writeJson(resolve(corpusDir, 'batches/style-batch-triple.json'), triple.batch);

  const whitespaceCss = '   \n\t\n  \n\t \n';
  writeText(resolve(corpusDir, 'edge/edge-whitespace.css'), whitespaceCss);
  const whitespaceBatch: StyleBatchFile = {
    schema: 'map-label-style-batch-v1', batchId: 'MB-EDGE-WHITESPACE', sheetId: 'SHEET-EDGE-WHITESPACE', version: 'edge',
    title: '仅空白批次', sourceFile: 'edge/edge-whitespace.css', sourceSha256: sha256(whitespaceCss), baseFontSizePx: 16, entries: [],
  };
  writeJson(resolve(corpusDir, 'edge/edge-whitespace.json'), whitespaceBatch);
  writeJson(resolve(corpusDir, 'edge/edge-reference-whitespace.json'), {
    schema: 'map-label-style-reference-v1', batchId: whitespaceBatch.batchId, sheetId: whitespaceBatch.sheetId, version: 'edge', title: '仅空白参照', records: [],
  } satisfies StyleReferenceFile);

  const singleValidCss = '.single-label {\n  font-size: 13px;\n}\n';
  writeText(resolve(corpusDir, 'edge/edge-single-valid.css'), singleValidCss);
  const singleValidBatch = buildBatchFromCss({
    batchId: 'MB-EDGE-SINGLE-VALID', sheetId: 'SHEET-EDGE-SINGLE-VALID', version: 'edge', title: '单条合法声明', sourceFile: 'edge/edge-single-valid.css', baseFontSizePx: 16,
  }, singleValidCss);
  writeJson(resolve(corpusDir, 'edge/edge-single-valid.json'), singleValidBatch);
  writeJson(resolve(corpusDir, 'edge/edge-reference-single-valid.json'), {
    schema: 'map-label-style-reference-v1', batchId: singleValidBatch.batchId, sheetId: singleValidBatch.sheetId, version: 'edge', title: '单条合法参照',
    records: [{ id: 'D0001', selector: '.single-label', name: 'font-size', value: '13px', status: 'effective', reasonCode: null } satisfies ReferenceRecord],
  } satisfies StyleReferenceFile);

  const singleBadCss = '.single-bad {\n  font-size: 9999px;\n}\n';
  writeText(resolve(corpusDir, 'edge/edge-single-bad.css'), singleBadCss);
  const singleBadBatch = buildBatchFromCss({
    batchId: 'MB-EDGE-SINGLE-BAD', sheetId: 'SHEET-EDGE-SINGLE-BAD', version: 'edge', title: '单条越界声明', sourceFile: 'edge/edge-single-bad.css', baseFontSizePx: 16,
  }, singleBadCss);
  writeJson(resolve(corpusDir, 'edge/edge-single-bad.json'), singleBadBatch);
  writeJson(resolve(corpusDir, 'edge/edge-reference-single-bad.json'), {
    schema: 'map-label-style-reference-v1', batchId: singleBadBatch.batchId, sheetId: singleBadBatch.sheetId, version: 'edge', title: '单条越界参照',
    records: [{ id: 'D0001', selector: '.single-bad', name: 'font-size', value: null, status: 'ineffective', reasonCode: 'unit-out-of-range' } satisfies ReferenceRecord],
  } satisfies StyleReferenceFile);

  const labelSets = generateLabelSets();
  writeJson(resolve(corpusDir, 'preview/labels-sparse.json'), labelSets.sparse);
  writeJson(resolve(corpusDir, 'preview/labels-dense.json'), labelSets.dense);
  const probeSelectors = (sheet: BuiltSheet) => sheet.rules.map((rule) => ({ ruleKey: rule.key, selector: rule.selector }));
  writeJson(resolve(corpusDir, 'preview/probes-base.json'), probeSelectors(baseSheet));
  writeJson(resolve(corpusDir, 'preview/probes-release.json'), probeSelectors(releaseSheet));

  const manifest: GeneratedManifest = {
    generatedAt: new Date().toISOString(),
    base: {
      batch: 'corpus/batches/style-batch-base.json',
      reference: 'corpus/references/style-reference-base.json',
      sheet: 'corpus/sheets/style-sheet-base.css',
      sha256: baseBatch.sourceSha256 ?? '',
      declarations: baseBatch.entries.length,
      referenceRecords: baseReference.records.length,
      uncovered: baseBatch.entries.length - baseReference.records.length,
    },
    release: {
      batch: 'corpus/batches/style-batch-release.json',
      reference: 'corpus/references/style-reference-release.json',
      sheet: 'corpus/sheets/style-sheet-release.css',
      sha256: releaseBatch.sourceSha256 ?? '',
      declarations: releaseBatch.entries.length,
      referenceRecords: releaseReference.records.length,
    },
    triple: {
      batch: 'corpus/batches/style-batch-triple.json',
      sheet: 'corpus/sheets/style-sheet-triple.css',
      sha256: triple.batch.sourceSha256 ?? '',
      declarations: triple.count,
    },
    edge: [
      'corpus/edge/edge-whitespace.json',
      'corpus/edge/edge-single-valid.json',
      'corpus/edge/edge-single-bad.json',
    ],
    preview: { sparse: labelSets.sparse.count, dense: labelSets.dense.count },
  };
  writeJson(resolve(corpusDir, 'manifest.json'), manifest);
  return manifest;
}
