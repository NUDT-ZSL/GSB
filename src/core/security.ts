export type UrlKind = 'empty' | 'station' | 'fragment' | 'relative' | 'external' | 'dangerous' | 'unsupported' | 'local-data';

export interface UrlClassification {
  kind: UrlKind;
  href: string;
  scheme: string;
  reason: string;
}

const CONTROL_AND_SPACES = /[\u0000-\u0020\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2060\ufeff]/g;
const PATH_TRAVERSAL = /(?:^|[/\\])\.\.(?:[/\\]|$)/;

function decodePercent(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

export function classifyUrl(raw: string): UrlClassification {
  const href = raw.trim();
  if (href.length === 0) {
    return { kind: 'empty', href, scheme: '', reason: '空目标' };
  }

  const probe = href.replace(CONTROL_AND_SPACES, '');
  const decodedProbe = decodePercent(probe);
  const lower = decodedProbe.toLowerCase();
  const schemeMatch = /^([a-z][a-z0-9+.-]*):/i.exec(decodedProbe);
  const scheme = schemeMatch?.[1]?.toLowerCase() ?? '';

  if (lower.startsWith('javascript:') || lower.startsWith('vbscript:')) {
    return { kind: 'dangerous', href, scheme: scheme || lower.split(':')[0], reason: '脚本协议' };
  }
  if (lower.startsWith('data:')) {
    if (/^data:image\/(?:png|jpe?g|gif|webp);/i.test(lower)) {
      return { kind: 'local-data', href, scheme: 'data', reason: '内嵌位图数据' };
    }
    return { kind: 'dangerous', href, scheme: 'data', reason: 'data 文档协议' };
  }
  if (lower.startsWith('file:')) {
    return { kind: 'dangerous', href, scheme: 'file', reason: '本地文件协议' };
  }
  if (scheme === 'http' || scheme === 'https') {
    return { kind: 'external', href, scheme, reason: '站外主机' };
  }
  if (scheme.length > 0) {
    return { kind: 'unsupported', href, scheme, reason: `不支持的 ${scheme} 协议` };
  }
  if (probe.startsWith('//')) {
    return { kind: 'external', href, scheme: '//', reason: '协议相对站外地址' };
  }
  if (probe.startsWith('#')) {
    return { kind: 'fragment', href, scheme: '', reason: '片段内锚点' };
  }
  if (probe.includes('\\') || PATH_TRAVERSAL.test(probe)) {
    return { kind: 'unsupported', href, scheme: '', reason: '路径包含反斜杠或上跳段' };
  }
  if (probe.startsWith('/')) {
    return { kind: 'station', href, scheme: '', reason: '站内绝对路径' };
  }
  return { kind: 'relative', href, scheme: '', reason: '站内相对路径' };
}

export function isStationUrl(classification: UrlClassification): boolean {
  return (
    classification.kind === 'station'
    || classification.kind === 'fragment'
    || classification.kind === 'relative'
    || classification.kind === 'empty'
    || classification.kind === 'local-data'
  );
}

export interface StyleDeclaration {
  property: string;
  value: string;
}

export interface StyleSanitizeResult {
  style: string;
  declarations: StyleDeclaration[];
  dangerous: boolean;
  boundary: boolean;
  reasons: string[];
}

const SAFE_STYLE_PROPERTIES = new Set([
  'color',
  'background-color',
  'font-weight',
  'font-style',
  'font-size',
  'font-family',
  'line-height',
  'letter-spacing',
  'word-spacing',
  'text-decoration',
  'text-decoration-color',
  'text-decoration-line',
  'text-decoration-style',
  'text-transform',
  'vertical-align',
  'white-space',
  'opacity',
  'border',
  'border-color',
  'border-style',
  'border-width',
  'border-radius',
]);

const UNSAFE_STYLE_PROPERTIES = new Set([
  'position',
  'inset',
  'top',
  'right',
  'bottom',
  'left',
  'z-index',
  'float',
  'clear',
  'display',
  'visibility',
  'overflow',
  'width',
  'height',
  'min-width',
  'min-height',
  'max-width',
  'max-height',
  'margin',
  'margin-top',
  'margin-right',
  'margin-bottom',
  'margin-left',
  'padding',
  'padding-top',
  'padding-right',
  'padding-bottom',
  'padding-left',
  'transform',
  'filter',
  'backdrop-filter',
  'clip-path',
  'mix-blend-mode',
  'content',
  'behavior',
  '-moz-binding',
  'cursor',
  'pointer-events',
]);

export function sanitizeStyle(raw: string): StyleSanitizeResult {
  const reasons: string[] = [];
  const declarations: StyleDeclaration[] = [];
  let dangerous = false;
  let boundary = false;

  const parts = raw.split(';');
  for (const part of parts) {
    const colon = part.indexOf(':');
    if (colon < 0) continue;
    const property = part.slice(0, colon).trim().toLowerCase();
    const value = part.slice(colon + 1).trim();
    if (!property || !value) continue;
    const lowerValue = value.toLowerCase();

    if (
      lowerValue.includes('url(')
      || lowerValue.includes('image-set(')
      || lowerValue.includes('expression(')
      || lowerValue.includes('javascript:')
      || lowerValue.includes('@import')
      || lowerValue.includes('behavior:')
      || lowerValue.includes('-moz-binding')
    ) {
      dangerous = true;
      reasons.push(`${property} 含 url()/expression()/javascript: 等资源或脚本向量`);
      continue;
    }
    if (/[<>{}`\\]/.test(value) || value.length > 200) {
      boundary = true;
      reasons.push(`${property} 的取值越过样式属性边界`);
      continue;
    }
    if (UNSAFE_STYLE_PROPERTIES.has(property)) {
      boundary = true;
      reasons.push(`${property} 会改变承载容器布局边界`);
      continue;
    }
    if (!SAFE_STYLE_PROPERTIES.has(property)) {
      continue;
    }
    declarations.push({ property, value });
  }

  return {
    style: declarations.map((declaration) => `${declaration.property}: ${declaration.value}`).join('; '),
    declarations,
    dangerous,
    boundary,
    reasons,
  };
}

export function looksLikeInjectedAttribute(text: string): boolean {
  return /(?:^|[\s"'>])on[a-z][a-z0-9_-]*\s*=/.test(text);
}

export function looksLikeDangerousProtocolText(text: string): boolean {
  return /(?:javascript|vbscript|data)\s*:/i.test(text);
}
