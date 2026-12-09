/**
 * 准入策略：标签、样式属性与链接/资源 URL 的白名单定义。
 * 该模块为纯逻辑，无 DOM 依赖，浏览器构建产物与 Node 侧共用同一份策略，
 * 以保证「被观测对象」与「审核裁定」归属同一构建。
 */

export const SITE_ORIGIN = 'http://127.0.0.1:5179';

/** 允许出现的 HTML 标签（富文本结构与内联样式载体）。 */
export const ALLOWED_TAGS = new Set([
  'a', 'b', 'strong', 'i', 'em', 'u', 's', 'p', 'br', 'span',
  'div', 'ul', 'ol', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
  'img', 'figure', 'figcaption', 'blockquote', 'small', 'mark', 'sub', 'sup',
]);

/** 链接/资源允许的协议（小写）。同源相对 URL 视为站内。 */
export const ALLOWED_PROTOCOLS = new Set(['http:', 'https:']);

/** http/https 下允许的主机白名单（站内主机 + 备案图床/文件床）。 */
export const ALLOWED_HOSTS = new Set([
  '127.0.0.1:5179',
  'image-cdn.example.com',
  'files.example.com',
]);

export type CssValueType = 'color' | 'length' | 'fontFamily' | 'imageUrl' | 'generic';

/** 允许保留的内联样式属性及其取值语义类别。 */
export const ALLOWED_STYLE_PROPS: Record<string, CssValueType> = {
  color: 'color',
  'background-color': 'color',
  'border-color': 'color',
  'font-size': 'length',
  'line-height': 'generic',
  'font-family': 'fontFamily',
  'font-weight': 'generic',
  'font-style': 'generic',
  'text-align': 'generic',
  'text-decoration': 'generic',
  'text-decoration-line': 'generic',
  'text-decoration-style': 'generic',
  'text-decoration-color': 'color',
  'text-decoration-thickness': 'length',
  'padding': 'length',
  'margin': 'length',
  'padding-top': 'length',
  'padding-right': 'length',
  'padding-bottom': 'length',
  'padding-left': 'length',
  'margin-top': 'length',
  'margin-right': 'length',
  'margin-bottom': 'length',
  'margin-left': 'length',
  'background-image': 'imageUrl',
};

/** 即使浏览器能解析也必须拒绝的可执行/危险关键字（小写包含匹配）。 */
export const FORBIDDEN_CSS_KEYWORDS = [
  'expression',
  'javascript:',
  'vbscript:',
  'data:',
  'file:',
  '@import',
  '-moz-binding',
  'behavior:',
];

/** URL 分层解码的最大层数，防御多层百分号编码绕过。 */
export const MAX_DECODE_LAYERS = 6;

/** 控制字符（C0/C1 与 DEL）及浏览器替换字符 U+FFFD，解析时会被丢弃或替换。 */
// eslint-disable-next-line no-control-regex
export const CONTROL_CHAR_RE = /[\u0000-\u001F\u007F-\u009F\uFFFD]/g;

/**
 * 去除控制字符，并把反斜杠归一化为正斜杠（IE 兼容绕过手法）。
 * 不做大小写折叠，大小写归一化交给 URL 解析器，保证可复核。
 */
export function normalizeRawUrl(raw: string): string {
  // 仅剥离控制字符；反斜杠归一化放在 stripBackslashes 中，
  // 且必须晚于 CSS 转义还原，否则会破坏 `\61` 这类十六进制转义。
  return raw.replace(CONTROL_CHAR_RE, '');
}

/** CSS 转义还原之后再做的反斜杠 -> 正斜杠归一化。 */
export function stripBackslashes(input: string): string {
  return input.replace(/\\/g, '/');
}

/** 安全的单层 decodeURIComponent，遇到畸形序列保留原串不抛异常。 */
export function safeDecode(input: string): string {
  try {
    return decodeURIComponent(input);
  } catch {
    return input;
  }
}

/**
 * 还原 CSS 字符串/标识符转义：
 * - 十六进制转义 `\61 ` / `\000061`（至多 6 位十六进制，可选一个空白终止符）
 * - 普通反斜杠转义 `\x` -> `x`
 * 用于识别经 CSS 转义隐藏的协议关键字。
 */
export function cssUnescape(input: string): string {
  let output = '';
  for (let i = 0; i < input.length; i += 1) {
    const ch = input[i];
    if (ch !== '\\') {
      output += ch;
      continue;
    }
    const hexMatch = /^[0-9a-fA-F]{1,6}\s?/.exec(input.slice(i + 1, i + 8));
    if (hexMatch) {
      const codePoint = Number.parseInt(hexMatch[0].trim(), 16);
      output += String.fromCodePoint(Number.isFinite(codePoint) ? codePoint : 0xFFFD);
      i += hexMatch[0].length;
      continue;
    }
    const next = input[i + 1];
    if (next !== undefined) {
      output += next;
      i += 1;
    }
  }
  return output;
}

/**
 * 逐层百分号解码，返回每一层的结果（第 0 层为输入本身）。
 * 任一层出现禁止协议/主机即可据此退回，任一层解码后不再变化则终止。
 */
export function decodeLayers(input: string, maxLayers = MAX_DECODE_LAYERS): string[] {
  const layers: string[] = [input];
  let current = input;
  for (let i = 0; i < maxLayers; i += 1) {
    const decoded = safeDecode(current);
    if (decoded === current) break;
    layers.push(decoded);
    current = decoded;
  }
  return layers;
}

export interface UrlVerdict {
  ok: boolean;
  /** 浏览器单步归一化后的绝对 URL（声明值的解析语义）。 */
  resolved: string;
  /** 触发退回的解码层级，-1 表示无。 */
  offendingLayer: number;
  /** 触发退回的具体取值。 */
  offendingValue: string | null;
  /** 触发原因码，供审核留档逐条复核。 */
  reason:
    | 'ok'
    | 'forbidden-protocol'
    | 'host-not-allowlisted'
    | 'nested-forbidden-protocol'
    | 'empty';
}

export interface ResolvedUrl {
  href: string;
  protocol: string;
  host: string;
}

/**
 * URL 安全分类。resolver 负责按浏览器语义把（可能相对的）URL 解析为绝对地址，
 * 浏览器侧用 <a>/URL 实现，Node 侧用 WHATWG URL 实现，语义一致。
 * 任一层解码结果出现白名单外协议即拒绝，覆盖多层编码绕过。
 */
export function classifyUrl(rawInput: string, resolver: (u: string) => ResolvedUrl): UrlVerdict {
  const normalized = stripBackslashes(normalizeRawUrl(rawInput));
  if (normalized.trim() === '') {
    return { ok: false, resolved: '', offendingLayer: -1, offendingValue: null, reason: 'empty' };
  }

  const head = resolver(normalized);
  // 候选解码层：多层百分号解码 + CSS 转义还原（含其再百分号解码结果），
  // 任一层暴露白名单外协议即拒绝，覆盖四类混淆的组合绕过。
  const percentLayers = decodeLayers(normalized);
  const cssLayer = stripBackslashes(cssUnescape(normalizeRawUrl(rawInput)));
  const layers = Array.from(
    new Set(
      [
        normalized,
        ...percentLayers.slice(1),
        cssLayer,
        ...decodeLayers(cssLayer).slice(1),
      ].map((layer) => stripBackslashes(normalizeRawUrl(layer))),
    ),
  );

  for (let layer = 1; layer < layers.length; layer += 1) {
    const candidate = layers[layer];
    const lowerCandidate = candidate.toLowerCase();
    if (
      lowerCandidate.startsWith('javascript:') ||
      lowerCandidate.startsWith('vbscript:') ||
      lowerCandidate.startsWith('data:') ||
      lowerCandidate.startsWith('file:')
    ) {
      return {
        ok: false,
        resolved: head.href,
        offendingLayer: layer,
        offendingValue: candidate,
        reason: 'nested-forbidden-protocol',
      };
    }
    let resolved: ResolvedUrl | null = null;
    try {
      resolved = resolver(candidate);
    } catch {
      resolved = null;
    }
    if (resolved && !ALLOWED_PROTOCOLS.has(resolved.protocol)) {
      return {
        ok: false,
        resolved: head.href,
        offendingLayer: layer,
        offendingValue: candidate,
        reason: 'nested-forbidden-protocol',
      };
    }
    if (
      resolved &&
      ALLOWED_PROTOCOLS.has(resolved.protocol) &&
      !ALLOWED_HOSTS.has(resolved.host)
    ) {
      return {
        ok: false,
        resolved: head.href,
        offendingLayer: layer,
        offendingValue: candidate,
        reason: 'host-not-allowlisted',
      };
    }
  }

  if (!ALLOWED_PROTOCOLS.has(head.protocol)) {
    return {
      ok: false,
      resolved: head.href,
      offendingLayer: 0,
      offendingValue: normalized,
      reason: 'forbidden-protocol',
    };
  }
  if (!ALLOWED_HOSTS.has(head.host)) {
    return {
      ok: false,
      resolved: head.href,
      offendingLayer: 0,
      offendingValue: normalized,
      reason: 'host-not-allowlisted',
    };
  }
  return { ok: true, resolved: head.href, offendingLayer: -1, offendingValue: null, reason: 'ok' };
}

/** 原始样式字符串的危险关键字静态扫描（大小写不敏感）。 */
export function containsForbiddenKeyword(rawCssValue: string): string | null {
  const lower = rawCssValue.toLowerCase();
  for (const keyword of FORBIDDEN_CSS_KEYWORDS) {
    if (lower.includes(keyword)) return keyword;
  }
  return null;
}

const FORBIDDEN_SCHEMES = ['javascript', 'vbscript', 'data', 'file'];

/**
 * 在剥离控制字符与 CSS 转义还原后的字符串上检测可执行/外部协议。
 * 覆盖「控制字符插入」与「CSS 十六进制转义」两类隐藏手法。
 */
export function detectHiddenScheme(input: string): string | null {
  const candidates = [
    input,
    input.replace(CONTROL_CHAR_RE, ''),
    cssUnescape(input.replace(CONTROL_CHAR_RE, '')),
  ];
  for (const candidate of candidates) {
    // 控制字符/空白可能插入协议关键字内部，压缩为无空白形式再匹配。
    const compact = candidate
      .replace(CONTROL_CHAR_RE, '')
      .replace(/\s+/g, '')
      .toLowerCase();
    const hit = FORBIDDEN_SCHEMES.find((scheme) => compact.includes(`${scheme}:`));
    if (hit) return hit;
  }
  return null;
}
