import { decodeCssIdent, tokenizeValue, type ValueToken } from './css-syntax.js';
import type { FailureCode } from './types.js';

export type ValueFamily =
  | 'length'
  | 'length-nonnegative'
  | 'length-or-percent'
  | 'number'
  | 'opacity'
  | 'integer'
  | 'color'
  | 'keyword'
  | 'font-family'
  | 'font-weight'
  | 'line-height'
  | 'text-shadow'
  | 'box-shadow'
  | 'transform'
  | 'custom';

export interface PropertyRule {
  name: string;
  family: ValueFamily;
  shorthand: boolean;
  minPx?: number;
  maxPx?: number;
  min?: number;
  max?: number;
  units?: string[];
  keywords?: string[];
  costWeight: number;
}

const LENGTH_UNITS = ['px', 'pt', 'pc', 'in', 'cm', 'mm', 'em', 'rem'];

export const PROPERTY_RULES: Record<string, PropertyRule> = {
  'font-family': { name: 'font-family', family: 'font-family', shorthand: false, costWeight: 0 },
  'font-size': { name: 'font-size', family: 'length', shorthand: false, minPx: 6, maxPx: 72, units: LENGTH_UNITS, costWeight: 1 },
  'font-weight': { name: 'font-weight', family: 'font-weight', shorthand: false, keywords: ['normal', 'bold'], costWeight: 0 },
  'font-style': { name: 'font-style', family: 'keyword', shorthand: false, keywords: ['normal', 'italic', 'oblique'], costWeight: 0 },
  'font-variant': { name: 'font-variant', family: 'keyword', shorthand: false, keywords: ['normal', 'small-caps'], costWeight: 0 },
  'line-height': { name: 'line-height', family: 'line-height', shorthand: false, min: 0, max: 10, units: [...LENGTH_UNITS, '%'], keywords: ['normal'], costWeight: 0 },
  'letter-spacing': { name: 'letter-spacing', family: 'length', shorthand: false, minPx: -10, maxPx: 40, units: LENGTH_UNITS, costWeight: 0 },
  'word-spacing': { name: 'word-spacing', family: 'length', shorthand: false, minPx: -20, maxPx: 80, units: LENGTH_UNITS, costWeight: 0 },
  'text-align': { name: 'text-align', family: 'keyword', shorthand: false, keywords: ['left', 'right', 'center', 'justify'], costWeight: 0 },
  'text-transform': { name: 'text-transform', family: 'keyword', shorthand: false, keywords: ['none', 'uppercase', 'lowercase', 'capitalize'], costWeight: 0 },
  'white-space': { name: 'white-space', family: 'keyword', shorthand: false, keywords: ['normal', 'nowrap', 'pre', 'pre-wrap', 'pre-line'], costWeight: 0 },
  'color': { name: 'color', family: 'color', shorthand: false, costWeight: 1 },
  'background-color': { name: 'background-color', family: 'color', shorthand: false, costWeight: 1 },
  'opacity': { name: 'opacity', family: 'opacity', shorthand: false, min: 0, max: 1, costWeight: 1 },
  'margin-top': { name: 'margin-top', family: 'length', shorthand: false, minPx: -120, maxPx: 240, units: LENGTH_UNITS, costWeight: 0 },
  'margin-right': { name: 'margin-right', family: 'length', shorthand: false, minPx: -120, maxPx: 240, units: LENGTH_UNITS, costWeight: 0 },
  'margin-bottom': { name: 'margin-bottom', family: 'length', shorthand: false, minPx: -120, maxPx: 240, units: LENGTH_UNITS, costWeight: 0 },
  'margin-left': { name: 'margin-left', family: 'length', shorthand: false, minPx: -120, maxPx: 240, units: LENGTH_UNITS, costWeight: 0 },
  'margin': { name: 'margin', family: 'length', shorthand: true, minPx: -120, maxPx: 240, units: LENGTH_UNITS, costWeight: 0 },
  'padding-top': { name: 'padding-top', family: 'length-nonnegative', shorthand: false, minPx: 0, maxPx: 120, units: LENGTH_UNITS, costWeight: 0 },
  'padding-right': { name: 'padding-right', family: 'length-nonnegative', shorthand: false, minPx: 0, maxPx: 120, units: LENGTH_UNITS, costWeight: 0 },
  'padding-bottom': { name: 'padding-bottom', family: 'length-nonnegative', shorthand: false, minPx: 0, maxPx: 120, units: LENGTH_UNITS, costWeight: 0 },
  'padding-left': { name: 'padding-left', family: 'length-nonnegative', shorthand: false, minPx: 0, maxPx: 120, units: LENGTH_UNITS, costWeight: 0 },
  'padding': { name: 'padding', family: 'length-nonnegative', shorthand: true, minPx: 0, maxPx: 120, units: LENGTH_UNITS, costWeight: 0 },
  'border-top-width': { name: 'border-top-width', family: 'length-nonnegative', shorthand: false, minPx: 0, maxPx: 24, units: LENGTH_UNITS, keywords: ['thin', 'medium', 'thick'], costWeight: 1 },
  'border-right-width': { name: 'border-right-width', family: 'length-nonnegative', shorthand: false, minPx: 0, maxPx: 24, units: LENGTH_UNITS, keywords: ['thin', 'medium', 'thick'], costWeight: 1 },
  'border-bottom-width': { name: 'border-bottom-width', family: 'length-nonnegative', shorthand: false, minPx: 0, maxPx: 24, units: LENGTH_UNITS, keywords: ['thin', 'medium', 'thick'], costWeight: 1 },
  'border-left-width': { name: 'border-left-width', family: 'length-nonnegative', shorthand: false, minPx: 0, maxPx: 24, units: LENGTH_UNITS, keywords: ['thin', 'medium', 'thick'], costWeight: 1 },
  'border-width': { name: 'border-width', family: 'length-nonnegative', shorthand: true, minPx: 0, maxPx: 24, units: LENGTH_UNITS, keywords: ['thin', 'medium', 'thick'], costWeight: 1 },
  'border-top-style': { name: 'border-top-style', family: 'keyword', shorthand: false, keywords: ['none', 'hidden', 'dotted', 'dashed', 'solid', 'double', 'groove', 'ridge', 'inset', 'outset'], costWeight: 1 },
  'border-right-style': { name: 'border-right-style', family: 'keyword', shorthand: false, keywords: ['none', 'hidden', 'dotted', 'dashed', 'solid', 'double', 'groove', 'ridge', 'inset', 'outset'], costWeight: 1 },
  'border-bottom-style': { name: 'border-bottom-style', family: 'keyword', shorthand: false, keywords: ['none', 'hidden', 'dotted', 'dashed', 'solid', 'double', 'groove', 'ridge', 'inset', 'outset'], costWeight: 1 },
  'border-left-style': { name: 'border-left-style', family: 'keyword', shorthand: false, keywords: ['none', 'hidden', 'dotted', 'dashed', 'solid', 'double', 'groove', 'ridge', 'inset', 'outset'], costWeight: 1 },
  'border-style': { name: 'border-style', family: 'keyword', shorthand: true, keywords: ['none', 'hidden', 'dotted', 'dashed', 'solid', 'double', 'groove', 'ridge', 'inset', 'outset'], costWeight: 1 },
  'border-top-color': { name: 'border-top-color', family: 'color', shorthand: false, costWeight: 1 },
  'border-right-color': { name: 'border-right-color', family: 'color', shorthand: false, costWeight: 1 },
  'border-bottom-color': { name: 'border-bottom-color', family: 'color', shorthand: false, costWeight: 1 },
  'border-left-color': { name: 'border-left-color', family: 'color', shorthand: false, costWeight: 1 },
  'border-color': { name: 'border-color', family: 'color', shorthand: true, costWeight: 1 },
  'border': { name: 'border', family: 'keyword', shorthand: true, costWeight: 2 },
  'border-top': { name: 'border-top', family: 'keyword', shorthand: true, costWeight: 2 },
  'border-right': { name: 'border-right', family: 'keyword', shorthand: true, costWeight: 2 },
  'border-bottom': { name: 'border-bottom', family: 'keyword', shorthand: true, costWeight: 2 },
  'border-left': { name: 'border-left', family: 'keyword', shorthand: true, costWeight: 2 },
  'background': { name: 'background', family: 'color', shorthand: true, costWeight: 1 },
  'border-radius': { name: 'border-radius', family: 'length-or-percent', shorthand: true, minPx: 0, maxPx: 120, units: [...LENGTH_UNITS, '%'], costWeight: 1 },
  'border-top-left-radius': { name: 'border-top-left-radius', family: 'length-or-percent', shorthand: false, minPx: 0, maxPx: 120, units: [...LENGTH_UNITS, '%'], costWeight: 1 },
  'border-top-right-radius': { name: 'border-top-right-radius', family: 'length-or-percent', shorthand: false, minPx: 0, maxPx: 120, units: [...LENGTH_UNITS, '%'], costWeight: 1 },
  'border-bottom-right-radius': { name: 'border-bottom-right-radius', family: 'length-or-percent', shorthand: false, minPx: 0, maxPx: 120, units: [...LENGTH_UNITS, '%'], costWeight: 1 },
  'border-bottom-left-radius': { name: 'border-bottom-left-radius', family: 'length-or-percent', shorthand: false, minPx: 0, maxPx: 120, units: [...LENGTH_UNITS, '%'], costWeight: 1 },
  'text-decoration': { name: 'text-decoration', family: 'keyword', shorthand: true, costWeight: 1 },
  'text-decoration-line': { name: 'text-decoration-line', family: 'keyword', shorthand: false, keywords: ['none', 'underline', 'overline', 'line-through', 'blink'], costWeight: 0 },
  'text-shadow': { name: 'text-shadow', family: 'text-shadow', shorthand: false, costWeight: 3 },
  'box-shadow': { name: 'box-shadow', family: 'box-shadow', shorthand: false, costWeight: 4 },
  'transform': { name: 'transform', family: 'transform', shorthand: false, costWeight: 1 },
  'position': { name: 'position', family: 'keyword', shorthand: false, keywords: ['static', 'relative', 'absolute', 'fixed'], costWeight: 0 },
  'pointer-events': { name: 'pointer-events', family: 'keyword', shorthand: false, keywords: ['auto', 'none'], costWeight: 0 },
  'cursor': { name: 'cursor', family: 'keyword', shorthand: false, keywords: ['auto', 'default', 'pointer', 'crosshair', 'move'], costWeight: 0 },
  'z-index': { name: 'z-index', family: 'integer', shorthand: false, min: -1, max: 9999, costWeight: 0 },
  'font': { name: 'font', family: 'keyword', shorthand: true, costWeight: 2 },
};

export const NAMED_COLORS: Record<string, [number, number, number, number]> = {
  black: [0, 0, 0, 1], white: [255, 255, 255, 1], red: [255, 0, 0, 1],
  blue: [0, 0, 255, 1], green: [0, 128, 0, 1], gray: [128, 128, 128, 1],
  grey: [128, 128, 128, 1], brown: [165, 42, 42, 1], orange: [255, 165, 0, 1],
  yellow: [255, 255, 0, 1], transparent: [0, 0, 0, 0], gold: [255, 215, 0, 1],
  navy: [0, 0, 128, 1], teal: [0, 128, 128, 1], purple: [128, 0, 128, 1],
  silver: [192, 192, 192, 1], maroon: [128, 0, 0, 1], olive: [128, 128, 0, 1],
  lime: [0, 255, 0, 1], aqua: [0, 255, 255, 1], cyan: [0, 255, 255, 1],
  fuchsia: [255, 0, 255, 1], magenta: [255, 0, 255, 1], pink: [255, 192, 203, 1],
  tan: [210, 180, 140, 1], beige: [245, 245, 220, 1], khaki: [240, 230, 140, 1],
  darkred: [139, 0, 0, 1], darkblue: [0, 0, 139, 1], darkgreen: [0, 100, 0, 1],
  chocolate: [210, 105, 30, 1], sienna: [160, 82, 45, 1], peru: [205, 133, 63, 1],
  saddlebrown: [139, 69, 19, 1], sandybrown: [244, 164, 96, 1],
};

export interface LengthContext {
  fontSizePx: number;
  rootFontSizePx: number;
}

export const DEFAULT_LENGTH_CONTEXT: LengthContext = { fontSizePx: 16, rootFontSizePx: 16 };

export function formatNumber(value: number): string {
  if (!Number.isFinite(value)) return '0';
  const rounded = Math.round(value * 1000) / 1000;
  return String(rounded);
}

export interface ColorTuple {
  r: number;
  g: number;
  b: number;
  a: number;
}

export function parseColor(input: string): ColorTuple | null {
  const text = input.trim().toLowerCase();
  if (NAMED_COLORS[text]) {
    const [r, g, b, a] = NAMED_COLORS[text];
    return { r, g, b, a };
  }
  const hexMatch = /^#([0-9a-f]{3,8})$/.exec(text);
  if (hexMatch) {
    let hex = hexMatch[1];
    if (hex.length === 3 || hex.length === 4) {
      hex = hex.split('').map((char) => char + char).join('');
    }
    const r = Number.parseInt(hex.slice(0, 2), 16);
    const g = Number.parseInt(hex.slice(2, 4), 16);
    const b = Number.parseInt(hex.slice(4, 6), 16);
    const a = hex.length === 8 ? Number.parseInt(hex.slice(6, 8), 16) / 255 : 1;
    return { r, g, b, a };
  }
  const funcMatch = /^rgba?\(([^)]*)\)$/.exec(text);
  if (funcMatch) {
    const parts = funcMatch[1].split(/[,\s/]+/).filter(Boolean);
    if (parts.length < 3) return null;
    const channel = (part: string): number => {
      if (part.endsWith('%')) return Math.round((Number.parseFloat(part) / 100) * 255);
      return Number.parseFloat(part);
    };
    const r = channel(parts[0]);
    const g = channel(parts[1]);
    const b = channel(parts[2]);
    const a = parts[3] === undefined ? 1 : Number.parseFloat(parts[3]);
    if ([r, g, b, a].some((value) => !Number.isFinite(value))) return null;
    return { r: Math.round(r), g: Math.round(g), b: Math.round(b), a };
  }
  const hslMatch = /^hsla?\(([^)]*)\)$/.exec(text);
  if (hslMatch) {
    const parts = hslMatch[1].split(/[,\s/]+/).filter(Boolean);
    if (parts.length < 3) return null;
    const h = Number.parseFloat(parts[0]);
    const s = Number.parseFloat(parts[1].endsWith('%') ? parts[1] : `${parts[1]}%`) / 100;
    const l = Number.parseFloat(parts[2].endsWith('%') ? parts[2] : `${parts[2]}%`) / 100;
    const a = parts[3] === undefined ? 1 : Number.parseFloat(parts[3]);
    return hslToRgb(h, s, l, a);
  }
  return null;
}

function hslToRgb(h: number, s: number, l: number, a: number): ColorTuple {
  const hue = ((h % 360) + 360) % 360;
  const c = (1 - Math.abs(2 * l - 1)) * s;
  const x = c * (1 - Math.abs(((hue / 60) % 2) - 1));
  const m = l - c / 2;
  let r = 0;
  let g = 0;
  let b = 0;
  if (hue < 60) [r, g, b] = [c, x, 0];
  else if (hue < 120) [r, g, b] = [x, c, 0];
  else if (hue < 180) [r, g, b] = [0, c, x];
  else if (hue < 240) [r, g, b] = [0, x, c];
  else if (hue < 300) [r, g, b] = [x, 0, c];
  else [r, g, b] = [c, 0, x];
  return { r: Math.round((r + m) * 255), g: Math.round((g + m) * 255), b: Math.round((b + m) * 255), a };
}

export function canonicalColor(input: string): string | null {
  const color = parseColor(input);
  if (!color) return null;
  if (color.a >= 0.999) {
    const hex = (value: number) => Math.max(0, Math.min(255, Math.round(value))).toString(16).padStart(2, '0');
    return `#${hex(color.r)}${hex(color.g)}${hex(color.b)}`;
  }
  return `rgba(${Math.round(color.r)}, ${Math.round(color.g)}, ${Math.round(color.b)}, ${formatNumber(color.a)})`;
}

export interface LengthResult {
  ok: boolean;
  canonical?: string;
  px?: number;
  failure?: { code: FailureCode; detail: string };
}

export function parseLengthToken(token: ValueToken, context: LengthContext): LengthResult {
  if (token.kind !== 'dimension' || token.value === undefined) {
    return { ok: false, failure: { code: 'unit-out-of-range', detail: `无法识别的长度值 ${token.raw}` } };
  }
  const numeric = Number.parseFloat(token.value);
  const unit = token.unit ?? '';
  if (!Number.isFinite(numeric)) {
    return { ok: false, failure: { code: 'unit-out-of-range', detail: `长度数值非法 ${token.raw}` } };
  }
  if (!LENGTH_UNITS.includes(unit)) {
    return { ok: false, failure: { code: 'unit-out-of-range', detail: `非法单位 "${unit || '无单位'}"（${token.raw}）` } };
  }
  let px: number;
  switch (unit) {
    case 'px': px = numeric; break;
    case 'pt': px = (numeric * 96) / 72; break;
    case 'pc': px = numeric * 16; break;
    case 'in': px = numeric * 96; break;
    case 'cm': px = (numeric * 96) / 2.54; break;
    case 'mm': px = (numeric * 96) / 25.4; break;
    case 'em': px = numeric * context.fontSizePx; break;
    case 'rem': px = numeric * context.rootFontSizePx; break;
    default: px = numeric;
  }
  return { ok: true, px, canonical: `${formatNumber(px)}px` };
}

export function parsePercentage(token: ValueToken): { ok: boolean; percent?: number; failure?: { code: FailureCode; detail: string } } {
  if (token.kind !== 'dimension' || token.unit !== '%' || token.value === undefined) {
    return { ok: false, failure: { code: 'unit-out-of-range', detail: `期望百分比，得到 ${token.raw}` } };
  }
  const numeric = Number.parseFloat(token.value);
  if (!Number.isFinite(numeric)) return { ok: false, failure: { code: 'unit-out-of-range', detail: `百分比数值非法 ${token.raw}` } };
  return { ok: true, percent: numeric };
}

export interface ValueCanonicalResult {
  ok: boolean;
  value: string | null;
  failureCode?: FailureCode;
  failureDetail?: string;
  costWeight?: number;
}

function canonicalFontFamily(raw: string): ValueCanonicalResult {
  const tokens = tokenizeValue(raw);
  const families: string[] = [];
  let current: string[] = [];
  const flush = () => {
    if (current.length === 0) return;
    const joined = current.join(' ').replace(/\s+/g, ' ').trim().toLowerCase();
    if (joined) families.push(joined);
    current = [];
  };
  for (const token of tokens) {
    if (token.kind === 'punct' && token.raw === ',') {
      flush();
    } else if (token.kind === 'string') {
      current.push(token.decoded ?? '');
    } else if (token.kind === 'word') {
      current.push(token.value ?? token.raw);
    } else {
      current.push(token.raw);
    }
  }
  flush();
  if (families.length === 0) {
    return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: 'font-family 缺少字体族' };
  }
  return { ok: true, value: families.join(', ') };
}

export function canonicalizeLonghand(
  propName: string,
  rawValue: string,
  context: LengthContext,
): ValueCanonicalResult {
  const rule = PROPERTY_RULES[propName];
  const trimmed = rawValue.trim();
  if (trimmed === '') {
    return { ok: false, value: null, failureCode: 'empty-value', failureDetail: `${propName} 取值为空` };
  }
  if (!rule) {
    const decoded = decodeName(propName);
    return { ok: false, value: null, failureCode: 'unknown-property', failureDetail: `未登记属性 ${decoded.canonical}` };
  }
  const tokens = tokenizeValue(trimmed);

  switch (rule.family) {
    case 'color': {
      const canonical = canonicalColor(trimmed);
      if (!canonical) return { ok: false, value: null, failureCode: 'invalid-value', failureDetail: `颜色值无法解析：${trimmed}` };
      return { ok: true, value: canonical, costWeight: rule.costWeight };
    }
    case 'font-family':
      return { ...canonicalFontFamily(trimmed), costWeight: rule.costWeight };
    case 'font-weight': {
      const first = tokens[0];
      if (first && first.kind === 'word' && (first.value === 'normal' || first.value === 'bold')) {
        return { ok: true, value: first.value === 'bold' ? '700' : '400', costWeight: 0 };
      }
      if (first && (first.kind === 'number' || first.kind === 'dimension') && first.value !== undefined) {
        const weight = Number.parseInt(first.value, 10);
        if (!Number.isInteger(weight) || weight < 100 || weight > 900 || weight % 100 !== 0) {
          return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `字重越界：${trimmed}（允许 100-900 整百）` };
        }
        return { ok: true, value: String(weight), costWeight: 0 };
      }
      return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `字重值非法：${trimmed}` };
    }
    case 'keyword': {
      const first = tokens[0];
      const keyword = (first?.value ?? first?.raw ?? '').toLowerCase();
      if (rule.keywords && !rule.keywords.includes(keyword)) {
        return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `${propName} 关键字越界：${keyword || trimmed}` };
      }
      return { ok: true, value: keyword, costWeight: rule.costWeight };
    }
    case 'integer': {
      const first = tokens[0];
      const numeric = first?.value !== undefined ? Number.parseFloat(first.value) : Number.NaN;
      if (!Number.isInteger(numeric) || (rule.min !== undefined && numeric < rule.min) || (rule.max !== undefined && numeric > rule.max)) {
        return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `${propName} 整数越界：${trimmed}` };
      }
      return { ok: true, value: String(numeric), costWeight: rule.costWeight };
    }
    case 'opacity': {
      const first = tokens[0];
      const numeric = first?.value !== undefined ? Number.parseFloat(first.value) : Number.NaN;
      if (!Number.isFinite(numeric) || numeric < 0 || numeric > 1) {
        return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `透明度越界（允许 0-1）：${trimmed}` };
      }
      return { ok: true, value: formatNumber(numeric), costWeight: rule.costWeight };
    }
    case 'number': {
      const first = tokens[0];
      const numeric = first?.value !== undefined ? Number.parseFloat(first.value) : Number.NaN;
      if (!Number.isFinite(numeric)) {
        return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `数值非法：${trimmed}` };
      }
      return { ok: true, value: formatNumber(numeric), costWeight: rule.costWeight };
    }
    case 'line-height': {
      const first = tokens[0];
      if (first && first.kind === 'word' && first.value === 'normal') {
        return { ok: true, value: 'normal', costWeight: 0 };
      }
      if (first && first.kind === 'number') {
        const numeric = Number.parseFloat(first.value ?? 'NaN');
        if (!Number.isFinite(numeric) || numeric < 0 || numeric > 10) {
          return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `line-height 倍数越界：${trimmed}` };
        }
        return { ok: true, value: formatNumber(numeric), costWeight: 0 };
      }
      if (first && first.kind === 'dimension') {
        if (first.unit === '%') {
          const percent = Number.parseFloat(first.value ?? 'NaN');
          if (!Number.isFinite(percent) || percent < 0 || percent > 300) {
            return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `line-height 百分比越界：${trimmed}` };
          }
          return { ok: true, value: `${formatNumber(percent)}%`, costWeight: 0 };
        }
        const length = parseLengthToken(first, context);
        if (!length.ok || length.px === undefined) return length.failure ? { ok: false, value: null, ...length.failure } : { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: trimmed };
        if (length.px < 0 || length.px > 120) {
          return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `line-height 长度越界：${length.canonical}` };
        }
        return { ok: true, value: length.canonical ?? null, costWeight: 0 };
      }
      return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `line-height 值非法：${trimmed}` };
    }
    case 'length':
    case 'length-nonnegative':
    case 'length-or-percent': {
      const first = tokens[0];
      if (rule.keywords && first && first.kind === 'word' && rule.keywords.includes((first.value ?? '').toLowerCase())) {
        return { ok: true, value: (first.value ?? '').toLowerCase(), costWeight: rule.costWeight };
      }
      if (first && first.kind === 'dimension' && first.unit === '%' && rule.family === 'length-or-percent') {
        const percent = parsePercentage(first);
        if (!percent.ok) return { ok: false, value: null, failureCode: percent.failure?.code ?? 'unit-out-of-range', failureDetail: percent.failure?.detail };
        if ((rule.min ?? 0) > 0 && (percent.percent ?? 0) < 0) {
          return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `百分比越界：${trimmed}` };
        }
        return { ok: true, value: `${formatNumber(percent.percent ?? 0)}%`, costWeight: rule.costWeight };
      }
      if (!first || first.kind !== 'dimension') {
        return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `长度值缺少单位或无法解析：${trimmed}` };
      }
      const length = parseLengthToken(first, context);
      if (!length.ok || length.px === undefined) {
        return { ok: false, value: null, failureCode: length.failure?.code ?? 'unit-out-of-range', failureDetail: length.failure?.detail ?? `长度非法：${trimmed}` };
      }
      if (rule.family === 'length-nonnegative' && length.px < 0) {
        return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `长度不允许负值：${length.canonical}` };
      }
      if (rule.minPx !== undefined && length.px < rule.minPx) {
        return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `取值低于下限 ${rule.minPx}px：${length.canonical}` };
      }
      if (rule.maxPx !== undefined && length.px > rule.maxPx) {
        return { ok: false, value: null, failureCode: 'unit-out-of-range', failureDetail: `取值超过上限 ${rule.maxPx}px：${length.canonical}` };
      }
      return { ok: true, value: length.canonical ?? null, costWeight: rule.costWeight };
    }
    case 'text-shadow':
    case 'box-shadow': {
      const shadow = canonicalizeShadowList(trimmed);
      if (!shadow.ok) return { ok: false, value: null, failureCode: 'invalid-value', failureDetail: shadow.detail ?? `阴影值无法解析：${trimmed}` };
      return { ok: true, value: shadow.value ?? null, costWeight: rule.costWeight + (shadow.layers ?? 1) - 1 };
    }
    case 'transform': {
      const transform = canonicalizeTransform(trimmed);
      if (!transform.ok) return { ok: false, value: null, failureCode: 'invalid-value', failureDetail: transform.detail ?? `transform 无法解析：${trimmed}` };
      return { ok: true, value: transform.value ?? null, costWeight: rule.costWeight };
    }
    case 'custom':
      return { ok: true, value: trimmed, costWeight: 0 };
    default:
      return { ok: true, value: trimmed.replace(/\s+/g, ' '), costWeight: 0 };
  }
}

export interface ShadowLayerCanonical {
  inset: boolean;
  offsetX: number;
  offsetY: number;
  blur: number;
  spread: number;
  color: ColorTuple;
}

export function splitTopLevelCommas(input: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let quote: string | null = null;
  let start = 0;
  for (let i = 0; i < input.length; i += 1) {
    const char = input[i];
    if (quote) {
      if (char === '\\') i += 1;
      else if (char === quote) quote = null;
      continue;
    }
    if (char === '"' || char === "'") quote = char;
    else if (char === '(') depth += 1;
    else if (char === ')') depth -= 1;
    else if (char === ',' && depth === 0) {
      parts.push(input.slice(start, i).trim());
      start = i + 1;
    }
  }
  parts.push(input.slice(start).trim());
  return parts.filter((part) => part.length > 0);
}

export function canonicalizeShadowList(raw: string): { ok: boolean; value?: string; layers?: number; detail?: string; parsed?: ShadowLayerCanonical[] } {
  if (raw.trim() === 'none') return { ok: true, value: 'none', layers: 0, parsed: [] };
  const layers = splitTopLevelCommas(raw);
  const parsed: ShadowLayerCanonical[] = [];
  const serialized: string[] = [];
  for (const layer of layers) {
    const tokens = tokenizeValue(layer);
    let inset = false;
    const lengths: number[] = [];
    let color: ColorTuple | null = null;
    for (const token of tokens) {
      if (token.kind === 'word' && (token.value ?? '').toLowerCase() === 'inset') {
        inset = true;
        continue;
      }
      if (token.kind === 'dimension' && token.unit === 'px' && token.value !== undefined) {
        lengths.push(Number.parseFloat(token.value));
        continue;
      }
      if (token.kind === 'number' && token.value !== undefined) {
        lengths.push(Number.parseFloat(token.value));
        continue;
      }
      const colorCandidate = canonicalColor(token.raw);
      if (colorCandidate) {
        const parsedColor = parseColor(token.raw);
        if (parsedColor) color = parsedColor;
      }
    }
    if (lengths.length < 2) {
      return { ok: false, detail: `阴影层缺少偏移量：${layer}` };
    }
    const [offsetX, offsetY, blur = 0, spread = 0] = lengths;
    if (!color) color = { r: 0, g: 0, b: 0, a: 1 };
    parsed.push({ inset, offsetX, offsetY, blur, spread, color });
    const colorText = color.a >= 0.999
      ? `#${[color.r, color.g, color.b].map((v) => Math.round(v).toString(16).padStart(2, '0')).join('')}`
      : `rgba(${Math.round(color.r)}, ${Math.round(color.g)}, ${Math.round(color.b)}, ${formatNumber(color.a)})`;
    serialized.push(
      `${inset ? 'inset ' : ''}${formatNumber(offsetX)}px ${formatNumber(offsetY)}px ${formatNumber(blur)}px ${formatNumber(spread)}px ${colorText}`,
    );
  }
  return { ok: true, value: serialized.join(', '), layers: parsed.length, parsed };
}

export interface TransformComponent {
  type: 'rotate' | 'translate' | 'scale';
  values: number[];
  unit?: string;
}

export function parseTransform(raw: string): TransformComponent[] | null {
  const tokens = tokenizeValue(raw);
  const components: TransformComponent[] = [];
  for (const token of tokens) {
    if (token.kind === 'function' && token.name) {
      const innerTokens = tokenizeValue(token.inner ?? '');
      const values: number[] = [];
      let unit = '';
      for (const inner of innerTokens) {
        if (inner.kind === 'punct' || inner.kind === 'word' && inner.raw === '') continue;
        if (inner.kind === 'dimension' && inner.value !== undefined) {
          values.push(Number.parseFloat(inner.value));
          unit = inner.unit ?? '';
        } else if (inner.kind === 'number' && inner.value !== undefined) {
          values.push(Number.parseFloat(inner.value));
        }
      }
      const rawType = token.name;
      const supported = ['rotate', 'translate', 'translatex', 'translatey', 'scale', 'scalex', 'scaley'];
      if (!rawType || !supported.includes(rawType)) return null;
      const type: TransformComponent['type'] = rawType === 'translatex' || rawType === 'translatey'
        ? 'translate'
        : rawType === 'scalex' || rawType === 'scaley'
          ? 'scale'
          : (rawType as TransformComponent['type']);
      components.push({ type, values, unit });
    }
  }
  if (components.length === 0) return null;
  for (const component of components) {
    if (component.type === 'rotate' && component.values.length < 1) return null;
    if ((component.type === 'translate' || component.type === 'scale') && component.values.length < 1) return null;
  }
  return components;
}

export function canonicalizeTransform(raw: string): { ok: boolean; value?: string; detail?: string; components?: TransformComponent[] } {
  if (raw.trim() === 'none') return { ok: true, value: 'none', components: [] };
  const components = parseTransform(raw);
  if (!components) return { ok: false, detail: `transform 无法解析：${raw}` };
  const serialized = components.map((component) => {
    if (component.type === 'rotate') return `rotate(${formatNumber(component.values[0] ?? 0)}${component.unit === 'deg' ? 'deg' : 'deg'})`;
    if (component.type === 'scale') return `scale(${component.values.map((v) => formatNumber(v)).join(', ')})`;
    return `translate(${component.values.map((v) => `${formatNumber(v)}px`).join(', ')})`;
  });
  return { ok: true, value: serialized.join(' ') , components };
}

export function decodeName(nameRaw: string): DecodedName {
  const decoded = decodeCssIdent(nameRaw);
  const isCustom = decoded.value.startsWith('--');
  return { canonical: isCustom ? decoded.value : decoded.value.toLowerCase(), escaped: decoded.escaped, malformed: decoded.malformed, isCustom };
}

interface DecodedName {
  canonical: string;
  escaped: boolean;
  malformed: boolean;
  isCustom: boolean;
}

export function canonicalNumberList(values: string[]): string {
  return values.map((value) => formatNumber(Number.parseFloat(value))).join(' ');
}
