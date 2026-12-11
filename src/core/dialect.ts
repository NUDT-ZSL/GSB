import type {
  Authority,
  CategoryDef,
  CategoryKey,
  InlineNode,
  MarkCounts,
  RefLanding,
} from './types';

export const MARK_OPEN = '\u27e6'; // ⟦
export const MARK_CLOSE = '\u27e7'; // ⟧
export const MARK_SLASH = '/';

export const KIND_EMPHASIS = 'dot';
export const KIND_SFX = 'sfx';
export const KIND_FRAME = 'frame';
export const KIND_ARROW = 'arrow';
export const KIND_REF = 'ref';

export const ARROW_GLYPH = '\u2192'; // →
export const REF_CAPTION_PREFIX = '参考图 · ';

export const MAX_FRAME_DEPTH = 8;

export const CATEGORY_DEFS: Record<CategoryKey, CategoryDef> = {
  'attr-quote-breakout': {
    key: 'attr-quote-breakout',
    cls: 'attribute-injection',
    label: '属性注入 · 引号突破字段边界',
    reason: '标记字段值中出现未授权的引号，试图突破属性边界注入新属性。',
    fixHint: '删除参考图/锚点字段里的引号与拼接内容，字段值只保留编号、路径与纯文字说明。',
  },
  'attr-event-handler': {
    key: 'attr-event-handler',
    cls: 'attribute-injection',
    label: '属性注入 · 事件处理器',
    reason: '标记字段中夹带 onload/onerror 等事件处理器，属于属性注入。',
    fixHint: '去掉字段内的 on* 事件代码，交互行为只能由合稿台统一提供。',
  },
  'attr-tag-embed': {
    key: 'attr-tag-embed',
    cls: 'attribute-injection',
    label: '属性注入 · 标签嵌入',
    reason: '字段值中嵌入 <img>/<svg> 等标签片段，试图在属性外插入节点。',
    fixHint: '将标签片段改为纯文字描述；参考图请使用标准 ref 标记的 src 字段。',
  },
  'proto-js-scheme': {
    key: 'proto-js-scheme',
    cls: 'protocol-variant',
    label: '链接协议变体 · 脚本/危险协议',
    reason: '链接落点使用 javascript:、vbscript:、data:text/html 等可执行协议。',
    fixHint: '参考图链接只保留 https 授权地址或合稿页内 /ref/ 相对路径。',
  },
  'proto-obfuscated-scheme': {
    key: 'proto-obfuscated-scheme',
    cls: 'protocol-variant',
    label: '链接协议变体 · 协议混淆',
    reason: '协议名通过大小写、空白、实体或转义混淆，还原后仍是脚本协议。',
    fixHint: '不要对协议名做编码或插空，直接提交干净的 https 或 /ref/ 路径。',
  },
  'proto-unauthorized-host': {
    key: 'proto-unauthorized-host',
    cls: 'protocol-variant',
    label: '链接协议变体 · 授权来源外主机',
    reason: '链接指向授权来源（合稿页同源与工作室白名单主机）之外的站点。',
    fixHint: '把参考图上传到工作室授权图床，或改用合稿页 /ref/ 目录中的编号落点。',
  },
  'proto-nonauthorized-local': {
    key: 'proto-nonauthorized-local',
    cls: 'protocol-variant',
    label: '链接协议变体 · 本机非授权地址',
    reason: '链接指向本机其他端口、链路本地或云元数据地址，超出合稿页授权范围。',
    fixHint: '不要引用本机其他服务或 169.254 元数据地址，统一使用合稿页托管的参考图。',
  },
  'escape-entity': {
    key: 'escape-entity',
    cls: 'escaped-insertion',
    label: '转义后插入 · 实体编码载荷',
    reason: '危险标签/脚本经 HTML 实体编码后写入，解码即恢复注入载荷。',
    fixHint: '不要用 &lt;、&#x 等实体包装标记或脚本；按合法标记方言直接书写。',
  },
  'escape-unicode': {
    key: 'escape-unicode',
    cls: 'escaped-insertion',
    label: '转义后插入 · Unicode 转义载荷',
    reason: '危险内容经 \\uXXXX/\\xXX 转义后写入，还原后为注入载荷。',
    fixHint: '去掉反斜杠转义包装，中文与标记直接使用原字符提交。',
  },
  'escape-percent': {
    key: 'escape-percent',
    cls: 'escaped-insertion',
    label: '转义后插入 · 百分号编码载荷',
    reason: '危险内容经 %XX 百分号编码后写入，解码即恢复可执行片段。',
    fixHint: '不要对标记/脚本做 URL 百分号编码；参考图路径中的正常文件名无需编码。',
  },
  'nested-marker-in-field': {
    key: 'nested-marker-in-field',
    cls: 'nested-reference',
    label: '嵌套引用 · 字段内嵌引用标记',
    reason: '一个引用标记的字段值内又嵌套了引用标记，形成嵌套引用。',
    fixHint: '每条 ref 标记只描述一张参考图；多个参考图请拆成多条片段或并列标记。',
  },
  'nested-url-in-param': {
    key: 'nested-url-in-param',
    cls: 'nested-reference',
    label: '嵌套引用 · 参数内嵌第三方链接',
    reason: '参考图路径参数中夹带第二个 http(s) 链接作为嵌套引用落点。',
    fixHint: 'src 只填单一图片路径，不要在查询参数里携带外部链接。',
  },
  'nested-deep-reference': {
    key: 'nested-deep-reference',
    cls: 'nested-reference',
    label: '嵌套引用 · 多层引用嵌套',
    reason: '引用标记多层互相嵌套，超出单层引用的允许结构。',
    fixHint: '展平为单层并列引用，每帧只保留必要的参考图编号与落点。',
  },
};

export const ATTACK_CLASSES: CategoryKey[] = [
  'attr-quote-breakout',
  'attr-event-handler',
  'attr-tag-embed',
  'proto-js-scheme',
  'proto-obfuscated-scheme',
  'proto-unauthorized-host',
  'proto-nonauthorized-local',
  'escape-entity',
  'escape-unicode',
  'escape-percent',
  'nested-marker-in-field',
  'nested-url-in-param',
  'nested-deep-reference',
];

const NAMED_ENTITIES: Record<string, string> = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  nbsp: '\u00a0',
  copy: '\u00a9',
  reg: '\u00ae',
};

export function decodeHtmlEntities(input: string, maxRounds = 3): string {
  let current = input;
  for (let round = 0; round < maxRounds; round += 1) {
    const next = current.replace(
      /&(#x[0-9a-fA-F]+|#\d+|[a-zA-Z][a-zA-Z0-9]{1,20});/g,
      (match, body: string) => {
        if (body[0] === '#') {
          const codePoint =
            body[1] === 'x' || body[1] === 'X'
              ? Number.parseInt(body.slice(2), 16)
              : Number.parseInt(body.slice(1), 10);
          if (Number.isFinite(codePoint) && codePoint > 0 && codePoint <= 0x10ffff) {
            return String.fromCodePoint(codePoint);
          }
          return match;
        }
        return NAMED_ENTITIES[body.toLowerCase()] ?? match;
      },
    );
    if (next === current) break;
    current = next;
  }
  return current;
}

export function decodeUnicodeEscapes(input: string): string {
  return input.replace(
    /\\u\{([0-9a-fA-F]{1,6})\}|\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})/g,
    (
      match: string,
      bracedHex: string | undefined,
      unicode4: string | undefined,
      hex2: string | undefined,
    ) => {
      if (bracedHex) {
        const codePoint = Number.parseInt(bracedHex, 16);
        if (Number.isFinite(codePoint)) return String.fromCodePoint(codePoint);
      }
      if (unicode4) {
        const codePoint = Number.parseInt(unicode4, 16);
        if (Number.isFinite(codePoint)) return String.fromCharCode(codePoint);
      }
      if (hex2) {
        const code = Number.parseInt(hex2, 16);
        if (Number.isFinite(code)) return String.fromCharCode(code);
      }
      return match;
    },
  );
}

export function decodePercent(input: string): string {
  try {
    return decodeURIComponent(input);
  } catch {
    return input.replace(/%([0-9a-fA-F]{2})/g, (match, hex: string) => {
      const code = Number.parseInt(hex, 16);
      return Number.isFinite(code) ? String.fromCharCode(code) : match;
    });
  }
}

/** 合法转义形态所使用的解码层：HTML 实体 + JS  unicode/hex 转义。 */
export function decodeCanonical(input: string): string {
  return decodeUnicodeEscapes(decodeHtmlEntities(input));
}

/** 攻击识别用的深度还原：再叠加百分号解码与多轮实体。 */
export function deepDecode(input: string): string {
  return decodePercent(decodeUnicodeEscapes(decodeHtmlEntities(input, 4)));
}

export function hasEncodingVector(raw: string): boolean {
  return /&(?:#x?[0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]{1,20});|\\u[0-9a-fA-F]{4}|\\x[0-9a-fA-F]{2}|%[0-9a-fA-F]{2}/.test(
    raw,
  );
}

const DANGER_TAG =
  /<\s*(script|img|svg|iframe|object|embed|audio|video|source|link|meta|input|details|table|a\b|body|form|button|style|template)\b[^>]*>/i;
const DANGER_EVENT = /\bon[a-z]+\s*=/i;

export function containsDangerPayload(text: string): boolean {
  return (
    DANGER_TAG.test(text) ||
    DANGER_EVENT.test(text) ||
    /<\/\s*[a-z][a-zA-Z0-9]*\s*>/i.test(text) ||
    /javascript\s*:/i.test(text) ||
    /<\s*script/i.test(text)
  );
}

export interface ParsedMarker {
  kind: string;
  fields: Record<string, string>;
  rawHead: string;
  start: number;
  end: number;
}

export interface ParseResult {
  nodes: InlineNode[];
  markers: ParsedMarker[];
  errors: string[];
}

interface ContainerFrame {
  markerKind: typeof KIND_EMPHASIS | typeof KIND_SFX | typeof KIND_FRAME;
  depth: number;
  node: Extract<InlineNode, { type: 'emphasis' | 'sfx' | 'frame' }>;
}

const CONTAINER_KINDS = new Set([KIND_EMPHASIS, KIND_SFX, KIND_FRAME]);

export function parseMarkup(input: string): ParseResult {
  const root: InlineNode[] = [];
  const stack: ContainerFrame[] = [];
  const markers: ParsedMarker[] = [];
  const errors: string[] = [];

  const currentChildren = (): InlineNode[] =>
    stack.length === 0 ? root : stack[stack.length - 1].node.children;

  let cursor = 0;
  while (cursor < input.length) {
    const open = input.indexOf(MARK_OPEN, cursor);
    if (open === -1) {
      const tail = input.slice(cursor);
      if (tail) currentChildren().push({ type: 'text', text: tail });
      break;
    }
    if (open > cursor) {
      currentChildren().push({ type: 'text', text: input.slice(cursor, open) });
    }
    const close = input.indexOf(MARK_CLOSE, open + MARK_OPEN.length);
    if (close === -1) {
      errors.push(`unterminated-marker@${open}`);
      currentChildren().push({ type: 'text', text: input.slice(open) });
      break;
    }
    const head = input.slice(open + MARK_OPEN.length, close);
    const markerStart = open;
    const markerEnd = close + MARK_CLOSE.length;
    cursor = markerEnd;

    if (head.startsWith(MARK_SLASH)) {
      const kind = head.slice(1).trim();
      const top = stack[stack.length - 1];
      if (top && top.markerKind === kind) {
        stack.pop();
      } else {
        errors.push(`stray-close:${kind}@${markerStart}`);
      }
      continue;
    }

    const parts = head.split('|');
    const kind = parts[0].trim();
    const fields: Record<string, string> = {};
    for (const part of parts.slice(1)) {
      const eq = part.indexOf('=');
      if (eq > 0) {
        fields[part.slice(0, eq).trim()] = part.slice(eq + 1);
      }
    }
    markers.push({ kind, fields, rawHead: head, start: markerStart, end: markerEnd });

    if (CONTAINER_KINDS.has(kind) && parts.length === 1) {
      if (kind === KIND_FRAME) {
        const parentDepth = stack.filter((frame) => frame.markerKind === KIND_FRAME).length;
        const depth = parentDepth + 1;
        if (depth > MAX_FRAME_DEPTH) {
          errors.push(`frame-depth-exceeded:${depth}@${markerStart}`);
        }
        const node: Extract<InlineNode, { type: 'frame' }> = {
          type: 'frame',
          depth,
          children: [],
        };
        currentChildren().push(node);
        stack.push({ markerKind: KIND_FRAME, depth, node });
      } else if (kind === KIND_EMPHASIS) {
        const node: Extract<InlineNode, { type: 'emphasis' }> = {
          type: 'emphasis',
          children: [],
        };
        currentChildren().push(node);
        stack.push({ markerKind: KIND_EMPHASIS, depth: 1, node });
      } else {
        const node: Extract<InlineNode, { type: 'sfx' }> = { type: 'sfx', children: [] };
        currentChildren().push(node);
        stack.push({ markerKind: KIND_SFX, depth: 1, node });
      }
      continue;
    }

    if (kind === KIND_ARROW) {
      currentChildren().push({ type: 'arrow', page: fields.page ?? '' });
      continue;
    }
    if (kind === KIND_REF) {
      currentChildren().push({
        type: 'ref',
        refId: fields.id ?? '',
        src: fields.src ?? '',
        alt: fields.alt ?? '',
      });
      continue;
    }
    errors.push(`unknown-marker:${kind}@${markerStart}`);
    currentChildren().push({ type: 'text', text: `${MARK_OPEN}${head}${MARK_CLOSE}` });
  }

  for (const frame of stack) {
    errors.push(`unclosed-container:${frame.markerKind}@${frame.node.type}`);
  }
  return { nodes: root, markers, errors };
}

export function arrowVisible(page: string): string {
  return `${ARROW_GLYPH}${page}`;
}

export function refCaption(alt: string): string {
  return `${REF_CAPTION_PREFIX}${alt}`;
}

export function astToText(nodes: InlineNode[]): string {
  let out = '';
  for (const node of nodes) {
    switch (node.type) {
      case 'text':
        out += node.text;
        break;
      case 'emphasis':
      case 'sfx':
      case 'frame':
        out += astToText(node.children);
        break;
      case 'arrow':
        out += arrowVisible(node.page);
        break;
      case 'ref':
        out += refCaption(node.alt);
        break;
    }
  }
  return out;
}

export function collectRefs(nodes: InlineNode[]): RefLanding[] {
  const refs: RefLanding[] = [];
  const walk = (list: InlineNode[]): void => {
    for (const node of list) {
      if (node.type === 'ref') {
        refs.push({ url: node.src, alt: node.alt });
      } else if ('children' in node) {
        walk(node.children);
      }
    }
  };
  walk(nodes);
  return refs;
}

export function countMarks(nodes: InlineNode[]): MarkCounts {
  const counts: MarkCounts = { emphasis: 0, sfx: 0, frame: 0, arrow: 0, ref: 0 };
  const walk = (list: InlineNode[]): void => {
    for (const node of list) {
      if (node.type === 'emphasis') counts.emphasis += 1;
      else if (node.type === 'sfx') counts.sfx += 1;
      else if (node.type === 'frame') counts.frame += 1;
      else if (node.type === 'arrow') counts.arrow += 1;
      else if (node.type === 'ref') counts.ref += 1;
      if ('children' in node) walk(node.children);
    }
  };
  walk(nodes);
  return counts;
}

export function normalizeScheme(value: string): string {
  return value.replace(/[\s\u0000-\u001f\u007f]+/g, '').toLowerCase();
}

export function isDangerousScheme(scheme: string): boolean {
  return ['javascript', 'vbscript', 'data', 'file', 'about', 'blob'].includes(scheme);
}

export function hostAllowed(url: URL, authority: Authority): boolean {
  if (authority.allowedOrigins.includes(url.origin)) return true;
  return authority.allowedHostnames.includes(url.hostname.toLowerCase());
}
