import { test } from 'node:test';
import assert from 'node:assert/strict';
import { decodeCssIdent, parseStylesheet, splitDeclaration, tokenizeValue } from '../src/core/css-syntax.js';
import { canonicalizeLonghand } from '../src/core/canonical.js';
import { expandShorthand } from '../src/core/shorthand.js';
import { resolveVarFunctions, VarMissingError } from '../src/core/vars.js';
import { adjudicateBatch } from '../src/core/adjudicate.js';
import { compareWithReference } from '../src/core/compare.js';
import type { StyleBatchFile, StyleReferenceFile } from '../src/core/types.js';

test('CSS 转义属性名解码：连字符转义、十六进制转义与残缺转义', () => {
  assert.equal(decodeCssIdent('font\\-size').value, 'font-size');
  assert.equal(decodeCssIdent('font\\-size').escaped, true);
  assert.equal(decodeCssIdent('\\63 olor').value, 'color');
  assert.equal(decodeCssIdent('font\\2d weight').value, 'font-weight');
  const malformed = decodeCssIdent('font-size\\');
  assert.equal(malformed.malformed, true);
  assert.equal(malformed.value, 'font-size');
});

test('样式表解析保留位置且区间可回切原文', () => {
  const css = '.a {\n  font-size: 14px;\n  color: #fff;\n}\n.b { margin: 1px 2px; }\n';
  const parsed = parseStylesheet(css);
  assert.equal(parsed.declarations.length, 3);
  assert.equal(parsed.rules.length, 2);
  const first = parsed.declarations[0];
  assert.equal(first.selector, '.a');
  assert.equal(first.position.line, 2);
  assert.equal(css.slice(first.position.offset, first.position.endOffset), first.text);
  assert.equal(first.text, 'font-size: 14px');
});

test('声明拆分识别未转义冒号与转义冒号', () => {
  assert.ok(splitDeclaration('font-size: 14px'));
  assert.equal(splitDeclaration('font-size\\: 14px'), null);
  assert.equal(splitDeclaration('no-colon-here'), null);
});

test('取值归一：颜色、pt 换算、字重与无单位行高', () => {
  assert.equal(canonicalizeLonghand('color', '#fff', { fontSizePx: 16, rootFontSizePx: 16 }).value, '#ffffff');
  assert.equal(canonicalizeLonghand('color', 'rgba(255,255,255,0.5)', { fontSizePx: 16, rootFontSizePx: 16 }).value, 'rgba(255, 255, 255, 0.5)');
  assert.equal(canonicalizeLonghand('font-size', '12pt', { fontSizePx: 16, rootFontSizePx: 16 }).value, '16px');
  assert.equal(canonicalizeLonghand('font-weight', 'bold', { fontSizePx: 16, rootFontSizePx: 16 }).value, '700');
  assert.equal(canonicalizeLonghand('line-height', '1.4', { fontSizePx: 16, rootFontSizePx: 16 }).value, '1.4');
  const bad = canonicalizeLonghand('font-size', '14pxx', { fontSizePx: 16, rootFontSizePx: 16 });
  assert.equal(bad.ok, false);
  assert.equal(bad.failureCode, 'unit-out-of-range');
});

test('简写展开：margin 四值映射、font 六子属性、border 分量', () => {
  const margin = expandShorthand('margin', '2px 4px', { fontSizePx: 16, rootFontSizePx: 16 });
  assert.equal(margin.ok, true);
  assert.deepEqual(margin.expansions.map((item) => [item.name, item.value]), [
    ['margin-top', '2px'], ['margin-right', '4px'], ['margin-bottom', '2px'], ['margin-left', '4px'],
  ]);
  const font = expandShorthand('font', 'italic 600 15px/1.25 "Noto Serif SC", serif', { fontSizePx: 16, rootFontSizePx: 16 });
  assert.equal(font.ok, true);
  assert.equal(font.expansions.find((item) => item.name === 'font-size')?.value, '15px');
  assert.equal(font.expansions.find((item) => item.name === 'line-height')?.value, '1.25');
  assert.equal(font.expansions.find((item) => item.name === 'font-family')?.value, 'noto serif sc, serif');
  const border = expandShorthand('border', '1px solid #c0392b', { fontSizePx: 16, rootFontSizePx: 16 });
  assert.equal(border.expansions.length, 12);
  assert.equal(border.expansions.find((item) => item.name === 'border-top-color')?.value, '#c0392b');
});

test('变量解析：定义替换带来源、未定义走回退、无回退抛错', () => {
  const lookup = (name: string) => (name === '--ink' ? { name, valueRaw: '#1f2a37', sourceId: 'D0001', selector: ':root' } : null);
  const resolved = resolveVarFunctions('var(--ink)', ':root', 'D0002', lookup);
  assert.equal(resolved.text, '#1f2a37');
  assert.equal(resolved.steps[0]?.sourceDeclarationId, 'D0001');
  const fallback = resolveVarFunctions('var(--missing, 12px)', '.x', 'D0009', lookup);
  assert.equal(fallback.text, '12px');
  assert.equal(fallback.steps[0]?.viaFallback, true);
  assert.throws(() => resolveVarFunctions('var(--nope)', '.x', 'D0010', lookup), VarMissingError);
});

test('整批裁定：转义属性、非法单位、重复覆盖、变量缺失与空值分类正确', () => {
  const batch: StyleBatchFile = {
    schema: 'map-label-style-batch-v1',
    batchId: 'T', sheetId: 'S', version: 'v', title: 't',
    entries: [
      { id: 'D0001', selector: '.a', text: 'font\\-size: 14px' },
      { id: 'D0002', selector: '.a', text: 'font-size: 15px' },
      { id: 'D0003', selector: '.b', text: 'font-size: 14pxx' },
      { id: 'D0004', selector: '.c', text: 'color: var(--ghost)' },
      { id: 'D0005', selector: '.d', text: 'color:' },
      { id: 'D0006', selector: '.e', text: 'font: 700 13px/1.4 sans-serif' },
    ],
  };
  const result = adjudicateBatch(batch);
  const byId = new Map(result.decisions.map((decision) => [decision.id, decision]));
  assert.equal(byId.get('D0001')?.name, 'font-size');
  assert.equal(byId.get('D0001')?.status, 'ineffective');
  assert.equal(byId.get('D0001')?.reasonCode, 'duplicate-covered');
  assert.equal(byId.get('D0001')?.cascade.winnerId, 'D0002');
  assert.equal(byId.get('D0002')?.status, 'effective');
  assert.equal(byId.get('D0003')?.reasonCode, 'unit-out-of-range');
  assert.equal(byId.get('D0004')?.reasonCode, 'var-fallback-missing');
  assert.equal(byId.get('D0005')?.reasonCode, 'empty-value');
  assert.equal(byId.get('D0006')?.status, 'effective');
  assert.ok((byId.get('D0006')?.trace.length ?? 0) >= 6);
  assert.equal(result.verdict, 'needs-revision');
});

test('参照比对：零差异通过，未覆盖条目单列', () => {
  const batch: StyleBatchFile = {
    schema: 'map-label-style-batch-v1', batchId: 'T2', sheetId: 'S2', version: 'v', title: 't2',
    entries: [
      { id: 'D0001', selector: '.a', text: 'font-size: 14px' },
      { id: 'D0002', selector: '.b', text: 'color: #fff' },
    ],
  };
  const result = adjudicateBatch(batch);
  const reference: StyleReferenceFile = {
    schema: 'map-label-style-reference-v1', batchId: 'T2', sheetId: 'S2', version: 'v', title: 'ref',
    records: [
      { id: 'D0001', selector: '.a', name: 'font-size', value: '14px', status: 'effective', reasonCode: null },
    ],
  };
  const comparison = compareWithReference(result, reference);
  assert.equal(comparison.normalizationMismatchCount, 0);
  assert.deepEqual(comparison.uncoveredIds, ['D0002']);
  assert.equal(comparison.pass, true);
});

test('分词器保留函数与字符串结构', () => {
  const tokens = tokenizeValue('rgba(255, 255, 255, 0.9)');
  const fn = tokens.find((token) => token.kind === 'function');
  assert.equal(fn?.name, 'rgba');
  assert.ok(fn?.inner.includes('255'));
  const family = tokenizeValue('"Noto Sans SC", sans-serif');
  assert.equal(family[0]?.kind, 'string');
  assert.equal(family[0]?.decoded, 'Noto Sans SC');
});
