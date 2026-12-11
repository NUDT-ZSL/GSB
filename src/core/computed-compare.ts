import {
  canonicalizeLonghand,
  canonicalizeShadowList,
  parseColor,
  parseTransform,
  type ColorTuple,
  type TransformComponent,
} from './canonical.js';

export interface ComputedCompareResult {
  ok: boolean;
  reason?: string;
}

const COLOR_PROPS = new Set([
  'color', 'background-color',
  'border-top-color', 'border-right-color', 'border-bottom-color', 'border-left-color',
]);

const LENGTH_PROPS = new Set([
  'font-size', 'letter-spacing', 'word-spacing',
  'margin-top', 'margin-right', 'margin-bottom', 'margin-left',
  'padding-top', 'padding-right', 'padding-bottom', 'padding-left',
  'border-top-width', 'border-right-width', 'border-bottom-width', 'border-left-width',
  'border-top-left-radius', 'border-top-right-radius', 'border-bottom-right-radius', 'border-bottom-left-radius',
]);

const KEYWORD_PROPS = new Set([
  'font-style', 'font-variant', 'font-weight', 'text-align', 'text-transform', 'white-space',
  'pointer-events', 'position', 'cursor', 'text-decoration-line',
  'border-top-style', 'border-right-style', 'border-bottom-style', 'border-left-style',
]);

function numericClose(actual: number, expected: number, tolerance: number): boolean {
  return Number.isFinite(actual) && Number.isFinite(expected) && Math.abs(actual - expected) <= tolerance;
}

function colorsClose(predicted: string, computed: string): boolean {
  const expected = parseColor(predicted);
  const actual = parseColor(computed);
  if (!expected || !actual) return predicted.trim().toLowerCase() === computed.trim().toLowerCase();
  return Math.abs(expected.r - actual.r) <= 2
    && Math.abs(expected.g - actual.g) <= 2
    && Math.abs(expected.b - actual.b) <= 2
    && Math.abs(expected.a - actual.a) <= 0.02;
}

function shadowLayersClose(predicted: string, computed: string): boolean {
  const expected = canonicalizeShadowList(predicted);
  const actual = canonicalizeShadowList(computed);
  if (!expected.ok || !actual.ok || !expected.parsed || !actual.parsed) return false;
  if (expected.parsed.length !== actual.parsed.length) return false;
  for (let i = 0; i < expected.parsed.length; i += 1) {
    const a = expected.parsed[i];
    const b = actual.parsed[i];
    if (a.inset !== b.inset) return false;
    if (!numericClose(a.offsetX, b.offsetX, 0.6) || !numericClose(a.offsetY, b.offsetY, 0.6)) return false;
    if (!numericClose(a.blur, b.blur, 0.6) || !numericClose(a.spread, b.spread, 0.6)) return false;
    const ca: ColorTuple = a.color;
    const cb: ColorTuple = b.color;
    if (Math.abs(ca.r - cb.r) > 3 || Math.abs(ca.g - cb.g) > 3 || Math.abs(ca.b - cb.b) > 3 || Math.abs(ca.a - cb.a) > 0.03) return false;
  }
  return true;
}

function transformMatrix(components: TransformComponent[]): [number, number, number, number, number, number] {
  let a = 1;
  let b = 0;
  let c = 0;
  let d = 1;
  let e = 0;
  let f = 0;
  for (const component of components) {
    if (component.type === 'rotate') {
      const angle = (component.values[0] ?? 0) * Math.PI / 180;
      const cos = Math.cos(angle);
      const sin = Math.sin(angle);
      const next: [number, number, number, number, number, number] = [cos, sin, -sin, cos, 0, 0];
      [a, b, c, d, e, f] = multiplyMatrix([a, b, c, d, e, f], next);
    } else if (component.type === 'scale') {
      const sx = component.values[0] ?? 1;
      const sy = component.values[1] ?? sx;
      [a, b, c, d, e, f] = multiplyMatrix([a, b, c, d, e, f], [sx, 0, 0, sy, 0, 0]);
    } else if (component.type === 'translate') {
      const tx = component.values[0] ?? 0;
      const ty = component.values[1] ?? 0;
      e += a * tx + c * ty;
      f += b * tx + d * ty;
    }
  }
  return [a, b, c, d, e, f];
}

function multiplyMatrix(
  m1: [number, number, number, number, number, number],
  m2: [number, number, number, number, number, number],
): [number, number, number, number, number, number] {
  const [a1, b1, c1, d1, e1, f1] = m1;
  const [a2, b2, c2, d2, e2, f2] = m2;
  return [
    a1 * a2 + c1 * b2,
    b1 * a2 + d1 * b2,
    a1 * c2 + c1 * d2,
    b1 * c2 + d1 * d2,
    a1 * e2 + c1 * f2 + e1,
    b1 * e2 + d1 * f2 + f1,
  ];
}

function transformsClose(predicted: string, computed: string): boolean {
  const expectedComponents = parseTransform(predicted);
  if (!expectedComponents) return predicted.trim() === computed.trim();
  const expectedMatrix = transformMatrix(expectedComponents);
  const matrixMatch = /matrix\(([^)]+)\)/.exec(computed.trim());
  if (!matrixMatch) return computed.trim() === 'none' && predicted.trim() === 'none';
  const actual = matrixMatch[1].split(',').map((part) => Number.parseFloat(part.trim()));
  if (actual.length !== 6 || actual.some((value) => !Number.isFinite(value))) return false;
  return expectedMatrix.every((value, index) => numericClose(value, actual[index], 1e-3));
}

export function valuesEquivalent(
  longhand: string,
  predicted: string,
  computedRaw: string,
  computedFontSizePx: number,
): ComputedCompareResult {
  const computed = computedRaw.trim();
  const expected = predicted.trim();
  if (computed === '') return { ok: false, reason: `浏览器计算值为空（${longhand}）` };

  if (longhand.startsWith('--')) {
    const norm = (value: string) => value.replace(/\s*,\s*/g, ',').replace(/\s+/g, ' ').trim().toLowerCase();
    return norm(expected) === norm(computed) ? { ok: true } : { ok: false, reason: `自定义属性 ${longhand}：裁定 "${expected}" vs 计算 "${computed}"` };
  }

  if (COLOR_PROPS.has(longhand)) {
    return colorsClose(expected, computed) ? { ok: true } : { ok: false, reason: `颜色 ${longhand}：裁定 "${expected}" vs 计算 "${computed}"` };
  }

  if (longhand === 'font-family') {
    const canonicalComputed = canonicalizeLonghand('font-family', computed, { fontSizePx: computedFontSizePx, rootFontSizePx: 16 });
    if (canonicalComputed.ok && canonicalComputed.value === expected) return { ok: true };
    return { ok: false, reason: `font-family：裁定 "${expected}" vs 计算 "${canonicalComputed.value ?? computed}"` };
  }

  if (longhand === 'text-shadow' || longhand === 'box-shadow') {
    return shadowLayersClose(expected, computed) ? { ok: true } : { ok: false, reason: `阴影 ${longhand}：裁定 "${expected}" vs 计算 "${computed}"` };
  }

  if (longhand === 'transform') {
    return transformsClose(expected, computed) ? { ok: true } : { ok: false, reason: `transform：裁定 "${expected}" vs 计算 "${computed}"` };
  }

  if (longhand === 'line-height') {
    if (expected === 'normal') {
      if (computed === 'normal') return { ok: true };
      const px = Number.parseFloat(computed);
      return numericClose(px, computedFontSizePx * 1.2, Math.max(1, computedFontSizePx * 0.35))
        ? { ok: true }
        : { ok: false, reason: `line-height normal：计算 "${computed}"` };
    }
    if (/^[+-]?\d+(\.\d+)?$/.test(expected)) {
      const expectedPx = Number.parseFloat(expected) * computedFontSizePx;
      const actualPx = Number.parseFloat(computed);
      return numericClose(actualPx, expectedPx, 0.6)
        ? { ok: true }
        : { ok: false, reason: `line-height：裁定倍数 ${expected}（≈${expectedPx}px）vs 计算 "${computed}"` };
    }
    const expectedPx = Number.parseFloat(expected);
    const actualPx = Number.parseFloat(computed);
    return numericClose(actualPx, expectedPx, 0.08)
      ? { ok: true }
      : { ok: false, reason: `line-height：裁定 "${expected}" vs 计算 "${computed}"` };
  }

  if (longhand === 'opacity') {
    return numericClose(Number.parseFloat(computed), Number.parseFloat(expected), 0.01)
      ? { ok: true }
      : { ok: false, reason: `opacity：裁定 "${expected}" vs 计算 "${computed}"` };
  }

  if ((longhand === 'letter-spacing' || longhand === 'word-spacing') && computed === 'normal') {
    const expectedZero = Number.parseFloat(expected) === 0;
    return expectedZero
      ? { ok: true }
      : { ok: false, reason: `${longhand}：裁定 "${expected}" vs 计算 "normal"` };
  }

  if (longhand === 'z-index') {
    return computed === expected ? { ok: true } : { ok: false, reason: `z-index：裁定 "${expected}" vs 计算 "${computed}"` };
  }

  if (LENGTH_PROPS.has(longhand)) {
    const expectedPx = Number.parseFloat(expected);
    const actualPx = Number.parseFloat(computed);
    if (!Number.isFinite(expectedPx) || !Number.isFinite(actualPx)) {
      return expected === computed ? { ok: true } : { ok: false, reason: `长度 ${longhand}：裁定 "${expected}" vs 计算 "${computed}"` };
    }
    return numericClose(actualPx, expectedPx, 0.08)
      ? { ok: true }
      : { ok: false, reason: `长度 ${longhand}：裁定 "${expected}px" vs 计算 "${computed}"` };
  }

  if (KEYWORD_PROPS.has(longhand)) {
    return computed.toLowerCase() === expected.toLowerCase()
      ? { ok: true }
      : { ok: false, reason: `关键字 ${longhand}：裁定 "${expected}" vs 计算 "${computed}"` };
  }

  const norm = (value: string) => value.replace(/\s+/g, ' ').trim().toLowerCase();
  return norm(computed) === norm(expected)
    ? { ok: true }
    : { ok: false, reason: `${longhand}：裁定 "${expected}" vs 计算 "${computed}"` };
}

export function selectorSpecificity(selector: string): [number, number, number] {
  let ids = 0;
  let classes = 0;
  let types = 0;
  const token = selector.trim();
  const withoutStrings = token.replace(/\[[^\]]*\]/g, (match) => {
    classes += 1;
    return '';
  });
  const idMatches = withoutStrings.match(/#[A-Za-z0-9_-]+/g) ?? [];
  ids += idMatches.length;
  const classMatches = withoutStrings.match(/\.[A-Za-z0-9_-]+/g) ?? [];
  classes += classMatches.length;
  const pseudoClassMatches = withoutStrings.match(/:[A-Za-z-]+(\([^)]*\))?/g) ?? [];
  classes += pseudoClassMatches.length;
  const cleaned = withoutStrings.replace(/#[A-Za-z0-9_-]+/g, ' ').replace(/\.[A-Za-z0-9_-]+/g, ' ').replace(/:[A-Za-z-]+(\([^)]*\))?/g, ' ').replace(/[>{+~]/g, ' ');
  const typeMatches = cleaned.match(/[A-Za-z][A-Za-z0-9_-]*/g) ?? [];
  types += typeMatches.length;
  return [ids, classes, types];
}

export function compareSpecificity(a: [number, number, number], b: [number, number, number]): number {
  for (let i = 0; i < 3; i += 1) {
    if (a[i] !== b[i]) return a[i] - b[i];
  }
  return 0;
}
