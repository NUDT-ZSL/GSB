import {
  PROPERTY_RULES,
  canonicalColor,
  canonicalizeLonghand,
  formatNumber,
  parseLengthToken,
  type LengthContext,
  type ValueCanonicalResult,
} from './canonical.js';
import { tokenizeValue, type ValueToken } from './css-syntax.js';
import type { FailureCode } from './types.js';

export interface ShorthandExpansion {
  name: string;
  value: string;
}

export interface ShorthandResult {
  ok: boolean;
  canonicalValue: string | null;
  expansions: ShorthandExpansion[];
  failureCode?: FailureCode;
  failureDetail?: string;
  costWeight: number;
}

const BORDER_STYLES = new Set(['none', 'hidden', 'dotted', 'dashed', 'solid', 'double', 'groove', 'ridge', 'inset', 'outset']);
const LINE_DECORATIONS = new Set(['none', 'underline', 'overline', 'line-through', 'blink']);
const DECORATION_STYLES = new Set(['solid', 'double', 'dotted', 'dashed', 'wavy']);
const WIDTH_KEYWORDS: Record<string, number> = { thin: 1, medium: 3, thick: 5 };
const SIDE_ORDER = ['top', 'right', 'bottom', 'left'] as const;

function fail(code: FailureCode, detail: string): ShorthandResult {
  return { ok: false, canonicalValue: null, expansions: [], failureCode: code, failureDetail: detail, costWeight: 0 };
}

function lengthTokenToPx(token: ValueToken, context: LengthContext): { ok: boolean; canonical?: string; px?: number; detail?: string } {
  if (token.kind === 'number' && token.value === '0') {
    return { ok: true, canonical: '0px', px: 0 };
  }
  if (token.kind !== 'dimension') {
    return { ok: false, detail: `期望长度，得到 ${token.raw}` };
  }
  const result = parseLengthToken(token, context);
  if (!result.ok || result.px === undefined) {
    return { ok: false, detail: result.failure?.detail ?? `长度非法：${token.raw}` };
  }
  return { ok: true, canonical: result.canonical, px: result.px };
}

function checkRange(propName: string, px: number): string | null {
  const rule = PROPERTY_RULES[propName];
  if (!rule) return null;
  if (rule.family === 'length-nonnegative' && px < 0) return `长度不允许负值：${formatNumber(px)}px`;
  if (rule.minPx !== undefined && px < rule.minPx) return `${propName} 取值低于下限 ${rule.minPx}px：${formatNumber(px)}px`;
  if (rule.maxPx !== undefined && px > rule.maxPx) return `${propName} 取值超过上限 ${rule.maxPx}px：${formatNumber(px)}px`;
  return null;
}

function mapFour(values: string[]): string[] {
  const [v0, v1 = v0, v2 = v0, v3 = v1] = values;
  return [v0, v1, v2, v3];
}

function expandFourValues(
  expansionNames: string[],
  rangeProp: string,
  shorthandName: string,
  tokens: ValueToken[],
  context: LengthContext,
  allowPercent = false,
): ShorthandResult {
  const lengthTokens = tokens.filter((token) => token.kind !== 'punct');
  if (lengthTokens.length < 1 || lengthTokens.length > 4) {
    return fail('unit-out-of-range', `${shorthandName} 简写需要 1-4 个长度值，得到 ${lengthTokens.length} 个`);
  }
  const canonical: string[] = [];
  for (const token of lengthTokens) {
    if (allowPercent && token.kind === 'dimension' && token.unit === '%') {
      const numeric = Number.parseFloat(token.value ?? 'NaN');
      if (!Number.isFinite(numeric)) return fail('unit-out-of-range', `百分比非法：${token.raw}`);
      canonical.push(`${formatNumber(numeric)}%`);
      continue;
    }
    const length = lengthTokenToPx(token, context);
    if (!length.ok || length.canonical === undefined || length.px === undefined) {
      return fail('unit-out-of-range', length.detail ?? `长度非法：${token.raw}`);
    }
    const rangeError = checkRange(rangeProp, length.px);
    if (rangeError) return fail('unit-out-of-range', rangeError);
    canonical.push(length.canonical);
  }
  const expanded = mapFour(canonical);
  const expansions: ShorthandExpansion[] = expansionNames.map((name, index) => ({
    name,
    value: expanded[index],
  }));
  return {
    ok: true,
    canonicalValue: canonical.join(' '),
    expansions,
    costWeight: PROPERTY_RULES[shorthandName]?.costWeight ?? 0,
  };
}

function expandKeywordFour(expansionNames: string[], shorthandName: string, raw: string): ShorthandResult {
  const tokens = tokenizeValue(raw).filter((token) => token.kind !== 'punct');
  if (tokens.length < 1 || tokens.length > 4) {
    return fail('unit-out-of-range', `${shorthandName} 简写需要 1-4 个关键字，得到 ${tokens.length} 个`);
  }
  const values = tokens.map((token) => (token.value ?? token.raw).toLowerCase());
  for (const value of values) {
    if (!BORDER_STYLES.has(value)) return fail('unit-out-of-range', `${shorthandName} 非法边框样式关键字：${value}`);
  }
  const expanded = mapFour(values);
  return {
    ok: true,
    canonicalValue: values.join(' '),
    expansions: expansionNames.map((name, index) => ({ name, value: expanded[index] })),
    costWeight: PROPERTY_RULES[shorthandName]?.costWeight ?? 1,
  };
}

function expandColorFour(propPrefix: string, raw: string): ShorthandResult {
  const tokens = tokenizeValue(raw).filter((token) => token.kind !== 'punct');
  if (tokens.length < 1 || tokens.length > 4) {
    return fail('unit-out-of-range', `${propPrefix}-color 简写需要 1-4 个颜色值，得到 ${tokens.length} 个`);
  }
  const colors: string[] = [];
  for (const token of tokens) {
    const canonical = canonicalColor(token.raw);
    if (!canonical) return fail('unit-out-of-range', `${propPrefix} 颜色无法解析：${token.raw}`);
    colors.push(canonical);
  }
  const expanded = mapFour(colors);
  return {
    ok: true,
    canonicalValue: colors.join(' '),
    expansions: SIDE_ORDER.map((side, index) => ({ name: `border-${side}-color`, value: expanded[index] })),
    costWeight: PROPERTY_RULES[`${propPrefix}-top-color`]?.costWeight ?? 1,
  };
}

interface BorderComponents {
  width: string;
  widthPx: number;
  style: string;
  color: string;
}

function parseBorderComponents(raw: string, context: LengthContext): BorderComponents | { error: ShorthandResult } {
  const tokens = tokenizeValue(raw);
  let width: string | null = null;
  let widthPx = 3;
  let style: string | null = null;
  let color: string | null = null;
  for (const token of tokens) {
    if (token.kind === 'punct') continue;
    const word = (token.value ?? token.raw).toLowerCase();
    if (WIDTH_KEYWORDS[word] !== undefined && token.kind === 'word') {
      width = `${WIDTH_KEYWORDS[word]}px`;
      widthPx = WIDTH_KEYWORDS[word];
      continue;
    }
    if (token.kind === 'dimension' && token.unit !== '%') {
      const length = lengthTokenToPx(token, context);
      if (!length.ok || length.canonical === undefined || length.px === undefined) {
        return { error: fail('unit-out-of-range', length.detail ?? `边框宽度非法：${token.raw}`) };
      }
      const rangeError = checkRange('border-top-width', length.px);
      if (rangeError) return { error: fail('unit-out-of-range', rangeError) };
      width = length.canonical;
      widthPx = length.px;
      continue;
    }
    if (token.kind === 'number' && token.value === '0') {
      width = '0px';
      widthPx = 0;
      continue;
    }
    if (BORDER_STYLES.has(word) && token.kind === 'word') {
      style = word;
      continue;
    }
    const colorCanonical = canonicalColor(token.raw);
    if (colorCanonical) {
      color = colorCanonical;
      continue;
    }
    return { error: fail('unit-out-of-range', `border 简写包含无法识别的分量：${token.raw}`) };
  }
  return {
    width: width ?? '3px',
    widthPx,
    style: style ?? 'none',
    color: color ?? 'currentcolor',
  };
}

function expandBorderSides(prop: string, raw: string, context: LengthContext): ShorthandResult {
  const parsed = parseBorderComponents(raw, context);
  if ('error' in parsed) return parsed.error;
  const sides: readonly string[] = prop === 'border' ? SIDE_ORDER : [prop.replace('border-', '')];
  const expansions: ShorthandExpansion[] = [];
  for (const side of sides) {
    expansions.push({ name: `border-${side}-width`, value: parsed.width });
    expansions.push({ name: `border-${side}-style`, value: parsed.style });
    expansions.push({ name: `border-${side}-color`, value: parsed.color });
  }
  return {
    ok: true,
    canonicalValue: `${parsed.width} ${parsed.style} ${parsed.color}`,
    expansions,
    costWeight: PROPERTY_RULES[prop]?.costWeight ?? 2,
  };
}

function expandTextDecoration(raw: string): ShorthandResult {
  const tokens = tokenizeValue(raw).filter((token) => token.kind !== 'punct');
  const lines: string[] = [];
  let style = 'solid';
  let color: string | null = null;
  let explicitStyle = false;
  for (const token of tokens) {
    const word = (token.value ?? token.raw).toLowerCase();
    if (LINE_DECORATIONS.has(word)) {
      lines.push(word);
      continue;
    }
    if (DECORATION_STYLES.has(word)) {
      style = word;
      explicitStyle = true;
      continue;
    }
    const canonical = canonicalColor(token.raw);
    if (canonical) {
      color = canonical;
      continue;
    }
    return fail('unit-out-of-range', `text-decoration 分量无法识别：${token.raw}`);
  }
  if (lines.length === 0) lines.push('underline');
  const lineValue = lines.join(' ');
  const expansions: ShorthandExpansion[] = [{ name: 'text-decoration-line', value: lineValue }];
  const canonicalParts = [lineValue];
  if (explicitStyle) {
    expansions.push({ name: 'text-decoration-style', value: style });
    canonicalParts.push(style);
  }
  if (color) {
    expansions.push({ name: 'text-decoration-color', value: color });
    canonicalParts.push(color);
  }
  return { ok: true, canonicalValue: canonicalParts.join(' '), expansions, costWeight: 1 };
}

function expandFont(raw: string, context: LengthContext): ShorthandResult {
  const tokens = tokenizeValue(raw);
  let style = 'normal';
  let variant = 'normal';
  let weight = '400';
  let sizeToken: ValueToken | null = null;
  let lineHeight: string | null = null;
  let index = 0;
  const lengthUnits = ['px', 'pt', 'pc', 'in', 'cm', 'mm', 'em', 'rem'];
  let sizeIndex = -1;
  for (let cursor = 0; cursor < tokens.length; cursor += 1) {
    const token = tokens[cursor];
    if (token.kind === 'dimension' && lengthUnits.includes(token.unit ?? '')) {
      sizeToken = token;
      sizeIndex = cursor;
      break;
    }
  }
  if (!sizeToken) {
    return fail('unit-out-of-range', `font 简写缺少 font-size：${raw}`);
  }
  for (let cursor = 0; cursor < sizeIndex; cursor += 1) {
    const token = tokens[cursor];
    if (token.kind === 'word') {
      const word = (token.value ?? token.raw).toLowerCase();
      if (word === 'italic' || word === 'oblique') style = word;
      else if (word === 'small-caps') variant = 'small-caps';
      else if (word === 'bold') weight = '700';
      else if (word === 'normal') weight = '400';
    } else if (token.kind === 'number') {
      const weightResult = canonicalizeLonghand('font-weight', token.raw, context);
      if (weightResult.ok && weightResult.value) weight = weightResult.value;
    }
  }
  let familyStart = sizeIndex + 1;
  if (tokens[familyStart] && tokens[familyStart].kind === 'punct' && tokens[familyStart].raw === '/') {
    const lineToken = tokens[familyStart + 1];
    if (!lineToken) return fail('unit-out-of-range', 'font 简写的 line-height 缺少取值');
    const result = canonicalizeLonghand('line-height', lineToken.raw, context);
    if (!result.ok || result.value === null) {
      return fail(result.failureCode ?? 'unit-out-of-range', result.failureDetail ?? 'line-height 非法');
    }
    lineHeight = result.value;
    familyStart += 2;
  }
  const sizeResult = canonicalizeLonghand('font-size', sizeToken.raw, context);
  if (!sizeResult.ok || sizeResult.value === null) {
    return fail(sizeResult.failureCode ?? 'unit-out-of-range', sizeResult.failureDetail ?? 'font-size 非法');
  }
  const size = sizeResult.value;
  if (lineHeight === null) lineHeight = 'normal';
  const familyTail = tokens.slice(familyStart).map((token) => token.raw).join(' ').trim();
  const familyResult: ValueCanonicalResult = canonicalizeLonghand('font-family', familyTail || 'sans-serif', context);
  if (!familyResult.ok || familyResult.value === null) {
    return fail(familyResult.failureCode ?? 'unit-out-of-range', familyResult.failureDetail ?? 'font-family 非法');
  }
  const family = familyResult.value;
  const canonicalValue = `${style} ${variant} ${weight} ${size}/${lineHeight} ${family}`;
  return {
    ok: true,
    canonicalValue,
    expansions: [
      { name: 'font-style', value: style },
      { name: 'font-variant', value: variant },
      { name: 'font-weight', value: weight },
      { name: 'font-size', value: size },
      { name: 'line-height', value: lineHeight },
      { name: 'font-family', value: family },
    ],
    costWeight: PROPERTY_RULES.font.costWeight,
  };
}

export function expandShorthand(prop: string, rawResolved: string, context: LengthContext): ShorthandResult {
  const rule = PROPERTY_RULES[prop];
  if (!rule || !rule.shorthand) {
    return fail('unknown-property', `非简写属性：${prop}`);
  }
  const raw = rawResolved.trim();
  switch (prop) {
    case 'margin':
      return expandFourValues(
        SIDE_ORDER.map((side) => `margin-${side}`),
        'margin-top',
        'margin',
        tokenizeValue(raw),
        context,
      );
    case 'padding':
      return expandFourValues(
        SIDE_ORDER.map((side) => `padding-${side}`),
        'padding-top',
        'padding',
        tokenizeValue(raw),
        context,
      );
    case 'border-width':
      return expandFourValues(
        SIDE_ORDER.map((side) => `border-${side}-width`),
        'border-top-width',
        'border-width',
        tokenizeValue(raw),
        context,
      );
    case 'border-style':
      return expandKeywordFour(
        SIDE_ORDER.map((side) => `border-${side}-style`),
        'border-style',
        raw,
      );
    case 'border-color':
      return expandColorFour('border', raw);
    case 'border-radius':
      return expandFourValues(
        ['border-top-left-radius', 'border-top-right-radius', 'border-bottom-right-radius', 'border-bottom-left-radius'],
        'border-top-left-radius',
        'border-radius',
        tokenizeValue(raw),
        context,
        true,
      );
    case 'border':
    case 'border-top':
    case 'border-right':
    case 'border-bottom':
    case 'border-left':
      return expandBorderSides(prop, raw, context);
    case 'text-decoration':
      return expandTextDecoration(raw);
    case 'font':
      return expandFont(raw, context);
    case 'background': {
      if (raw === 'none') {
        return { ok: true, canonicalValue: 'none', expansions: [{ name: 'background-color', value: 'rgba(0, 0, 0, 0)' }], costWeight: 1 };
      }
      const color = canonicalColor(raw);
      if (!color) return fail('unit-out-of-range', `background 简写仅支持颜色分量，无法解析：${raw}`);
      return { ok: true, canonicalValue: color, expansions: [{ name: 'background-color', value: color }], costWeight: 1 };
    }
    default:
      return fail('unknown-property', `未实现的简写展开：${prop}`);
  }
}
