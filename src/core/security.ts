import { decodeForScan, hasStackedEntityEncoding, locate, sourceSnippet } from './entities.js';
import { walkElements, type RawAttribute, type RawElement, type RawNode } from './tokenizer.js';
import { CATEGORY_META, type AdjudicationIssue, type IssueCategory } from './types.js';

const DANGEROUS_TAGS = new Set([
  'script',
  'iframe',
  'object',
  'embed',
  'link',
  'meta',
  'base',
  'form',
  'input',
  'textarea',
  'select',
  'video',
  'audio',
  'source',
  'track',
  'frame',
  'frameset',
  'applet',
]);

const URL_ATTRS = new Set([
  'href',
  'src',
  'poster',
  'action',
  'formaction',
  'background',
  'srcset',
  'xlink:href',
  'data-src',
  'data-url',
]);

const EVENT_ATTR_RE = /^on[a-z0-9_-]+$/i;
const UNSAFE_SCHEME_RE = /^(?:javascript|vbscript|data|file|blob|about|ws|wss|chrome|chrome-extension)\s*:/i;
const NESTED_DANGER_RE =
  /<\s*(?:script|iframe|object|embed|link|meta|base|form|input|img|svg|foreignObject|use|math)\b|(?:on[a-z]+\s*=)|(?:javascript|vbscript|data\s*:\s*text\/html)\s*:/i;

interface ScanContext {
  source: string;
  nodes: RawNode[];
  truncated: boolean;
  comments: number;
  declarations: number;
  origin: string;
}

interface IssueDraft {
  category: IssueCategory;
  code: string;
  message: string;
  index: number;
  token: string;
  field: string;
  priority: number;
}

function addIssue(list: IssueDraft[], issue: IssueDraft): void {
  if (
    list.some(
      (existing) =>
        existing.category === issue.category &&
        existing.code === issue.code &&
        existing.index === issue.index &&
        existing.token === issue.token,
    )
  ) {
    return;
  }
  list.push(issue);
}

function styleIsHidden(value: string): boolean {
  const compact = value.toLowerCase().replace(/\s+/g, '');
  return (
    /display\s*:\s*none/.test(compact) ||
    /visibility\s*:\s*hidden/.test(compact) ||
    /opacity\s*:\s*0(?:[;\s]|$)/.test(compact) ||
    /content-visibility\s*:\s*hidden/.test(compact)
  );
}

function nodeIsHidden(node: RawElement, ancestors: RawElement[]): boolean {
  const self = node.attrs.some((attr) => {
    if (attr.name === 'hidden' || attr.name === 'inert') return true;
    if (attr.name === 'aria-hidden' && attr.value.trim().toLowerCase() === 'true') return true;
    if (attr.name === 'style' && styleIsHidden(attr.value)) return true;
    if ((attr.name === 'class' || attr.name === 'data-class') && /\b(?:hidden|sr-only|invisible)\b/i.test(attr.value)) {
      return true;
    }
    return false;
  });
  if (self) return true;
  return ancestors.some((ancestor) =>
    ancestor.attrs.some((attr) => {
      if (attr.name === 'hidden' || attr.name === 'inert') return true;
      if (attr.name === 'aria-hidden' && attr.value.trim().toLowerCase() === 'true') return true;
      if (attr.name === 'class' && /\b(?:hidden|sr-only|invisible)\b/i.test(attr.value)) return true;
      if (attr.name === 'style' && styleIsHidden(attr.value)) return true;
      return false;
    }),
  );
}

function tabIndexOf(node: RawElement): number | null {
  const attr = node.attrs.find((item) => item.name === 'tabindex');
  if (!attr) return null;
  const value = Number.parseInt(attr.value, 10);
  if (!Number.isFinite(value)) return -1;
  return Math.max(-1, Math.min(32767, value));
}

function isFocusCandidate(node: RawElement): boolean {
  if (node.tag === 'a' && node.attrs.some((attr) => attr.name === 'href')) return true;
  if (node.tag === 'button') return true;
  if (node.tag === 'input' || node.tag === 'select' || node.tag === 'textarea') return true;
  return tabIndexOf(node) !== null && (tabIndexOf(node) ?? -1) >= 0;
}

function isSvgContext(node: RawElement, ancestors: RawElement[]): boolean {
  return node.tag === 'svg' || ancestors.some((ancestor) => ancestor.tag === 'svg');
}

function isSafeLocalPath(value: string): boolean {
  const trimmed = value.trim();
  if (!trimmed) return true;
  if (trimmed.startsWith('#')) return true;
  if (trimmed.startsWith('/') && !trimmed.startsWith('//')) {
    if (/[\\\u0000-\u001f\s]/.test(trimmed)) return false;
    if (trimmed.split('/').some((part) => part === '..' || part === '.')) return false;
    return true;
  }
  return false;
}

function decodeUrlForInspection(value: string): string {
  return decodeForScan(value, 3)
    .replace(/[\u0000-\u0020\u007f]+/g, '')
    .replace(/&#(?:x[0-9a-f]+|\d+);?/gi, '')
    .toLowerCase();
}

function urlIsExternal(value: string, ctx: ScanContext): boolean {
  const decoded = decodeUrlForInspection(value);
  if (UNSAFE_SCHEME_RE.test(decoded)) return true;
  if (decoded.startsWith('//') || decoded.includes('\\\\')) return true;
  if (/^[a-z][a-z0-9+.-]*:/.test(decoded)) {
    try {
      const url = new URL(value.trim());
      if (url.origin === ctx.origin) return false;
      return url.protocol === 'http:' || url.protocol === 'https:';
    } catch {
      return true;
    }
  }
  if (decoded.includes('url(') && /(?:https?:|\/\/)/.test(decoded)) return true;
  return !isSafeLocalPath(value);
}

function inspectAttribute(
  node: RawElement,
  attr: RawAttribute,
  ancestors: RawElement[],
  ctx: ScanContext,
  drafts: IssueDraft[],
): void {
  if (EVENT_ATTR_RE.test(attr.name)) {
    addIssue(drafts, {
      category: 'external-reference',
      code: 'external-event-handler',
      message: `属性 ${attr.name} 会在激活后执行脚本行为`,
      index: attr.index,
      token: attr.raw,
      field: `@${attr.name}`,
      priority: 10,
    });
  }

  if ((attr.name === 'style' || attr.name === 'class') && /url\s*\(/i.test(attr.value)) {
    addIssue(drafts, {
      category: 'external-reference',
      code: 'external-style-url',
      message: '样式属性包含 url() 引用，可能触发外部请求',
      index: attr.index,
      token: attr.raw,
      field: `@${attr.name}`,
      priority: 12,
    });
  }

  const standardSvgNamespace = attr.value.trim() === 'http://www.w3.org/2000/svg';
  if (attr.name === 'xmlns' && !standardSvgNamespace && !isSafeLocalPath(attr.value)) {
    addIssue(drafts, {
      category: 'embedded-vector',
      code: 'vector-foreign-namespace',
      message: '内嵌矢量声明了非本地命名空间',
      index: attr.index,
      token: attr.raw,
      field: '@xmlns',
      priority: 22,
    });
  }

  if (!URL_ATTRS.has(attr.name)) return;
  const svgContext = isSvgContext(node, ancestors);
  const svgResourceAttr = attr.name === 'xlink:href' || (svgContext && (attr.name === 'href' || attr.name === 'src'));
  if (svgResourceAttr) {
    if (urlIsExternal(attr.value, ctx) || /(?:^|[,\s])(?:https?:|\/\/)/i.test(attr.value)) {
      addIssue(drafts, {
        category: 'embedded-vector',
        code: 'vector-external-resource',
        message: '内嵌矢量引用了外部资源',
        index: attr.index,
        token: attr.raw,
        field: `@${attr.name}`,
        priority: 20,
      });
    }
    return;
  }

  if (urlIsExternal(attr.value, ctx)) {
    addIssue(drafts, {
      category: 'external-reference',
      code: 'external-url-reference',
      message: `属性 ${attr.name} 指向站外主机或危险协议`,
      index: attr.index,
      token: attr.raw,
      field: `@${attr.name}`,
      priority: 11,
    });
  }
}

function inspectElement(
  node: RawElement,
  ancestors: RawElement[],
  ctx: ScanContext,
  drafts: IssueDraft[],
): void {
  if (DANGEROUS_TAGS.has(node.tag)) {
    addIssue(drafts, {
      category: 'external-reference',
      code: `external-tag-${node.tag}`,
      message: `片段包含可触发外部请求或脚本行为的 <${node.tag}>`,
      index: node.index,
      token: `<${node.tag}>`,
      field: 'tag',
      priority: 8,
    });
  }

  if (node.tag === 'math') {
    addIssue(drafts, {
      category: 'embedded-vector',
      code: 'vector-math-namespace',
      message: 'MathML 外来命名空间内容不得进入灯位提示卡',
      index: node.index,
      token: '<math>',
      field: 'tag',
      priority: 21,
    });
  }

  const inSvg = isSvgContext(node, ancestors);
  if (inSvg && ['foreignobject', 'use', 'image', 'script', 'animate', 'animatemotion', 'animatetransform', 'set'].includes(node.tag)) {
    addIssue(drafts, {
      category: 'embedded-vector',
      code: `vector-unsafe-${node.tag}`,
      message: `内嵌矢量包含不适用于提示卡的 <${node.tag}> 承载`,
      index: node.index,
      token: `<${node.tag}>`,
      field: 'tag',
      priority: node.tag === 'foreignobject' ? 18 : 20,
    });
  }

  for (const attr of node.attrs) {
    inspectAttribute(node, attr, ancestors, ctx, drafts);
  }

  if (nodeIsHidden(node, ancestors) && isFocusCandidate(node)) {
    addIssue(drafts, {
      category: 'hidden-focus-order',
      code: 'hidden-focusable-inline',
      message: '隐藏容器中的行内元素仍带有可聚焦标记，Tab 顺序会落入不可见节点',
      index: node.index,
      token: `<${node.tag}>`,
      field: 'focus-order',
      priority: 30,
    });
  }
}

function findEntityStack(source: string): IssueDraft | null {
  if (!hasStackedEntityEncoding(source) && !/&#(?:38|x26);/i.test(source)) return null;
  const decoded = decodeForScan(source, 5);
  if (!NESTED_DANGER_RE.test(decoded)) return null;
  const index = source.search(/&(?:amp|#38|#x26);/i);
  return {
    category: 'entity-stack',
    code: 'entity-multilayer-danger',
    message: '实体编码叠加后还原出标签、事件属性或外部引用',
    index: Math.max(0, index),
    token: sourceSnippet(source, Math.max(0, index), 20),
    field: 'source',
    priority: 2,
  };
}

export interface ScanResult {
  issues: AdjudicationIssue[];
  primaryCategory: IssueCategory | null;
}

export function scanSource(
  source: string,
  nodes: RawNode[],
  options: { origin: string; truncated: boolean; comments: number; declarations: number },
): ScanResult {
  const ctx: ScanContext = {
    source,
    nodes,
    origin: options.origin,
    truncated: options.truncated,
    comments: options.comments,
    declarations: options.declarations,
  };
  const drafts: IssueDraft[] = [];

  const entityIssue = findEntityStack(source);
  if (entityIssue) addIssue(drafts, entityIssue);

  walkElements(nodes, (node, ancestors) => inspectElement(node, ancestors, ctx, drafts));

  if (options.comments > 0) {
    const index = source.indexOf('<!--');
    addIssue(drafts, {
      category: 'external-reference',
      code: 'external-comment-residue',
      message: '片段中的注释可能遮蔽未公开标记，需移除后重提',
      index: Math.max(0, index),
      token: '<!--',
      field: 'source',
      priority: 13,
    });
  }
  if (options.declarations > 0) {
    const index = source.search(/<[!?]/);
    addIssue(drafts, {
      category: 'external-reference',
      code: 'external-declaration',
      message: '片段包含文档声明或处理指令，不得进入提示卡',
      index: Math.max(0, index),
      token: source.slice(Math.max(0, index), Math.max(0, index) + 12),
      field: 'source',
      priority: 13,
    });
  }

  drafts.sort((left, right) => left.priority - right.priority || left.index - right.index || left.code.localeCompare(right.code));

  const issues: AdjudicationIssue[] = drafts.map((draft) => {
    const meta = CATEGORY_META[draft.category];
    return {
      category: draft.category,
      code: draft.code,
      message: draft.message,
      evidence: sourceSnippet(source, draft.index),
      location: locate(source, draft.index, draft.field, draft.token),
      hint: meta.hint,
    };
  });

  return {
    issues,
    primaryCategory: issues[0]?.category ?? null,
  };
}
