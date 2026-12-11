import { decodeEntities, decodeEntitiesDeep, rawRangeForSpan, type DecodedText } from './entities.js';
import { makeLocation, stableFingerprint } from './location.js';
import {
  classifyUrl,
  isStationUrl,
  looksLikeInjectedAttribute,
  sanitizeStyle,
  type UrlClassification,
} from './security.js';
import { tokenize, type MarkupToken, type TagToken } from './tokenizer.js';
import type {
  AdjudicationIssue,
  IssueCategory,
  Placement,
  SanitizedNode,
  Verdict,
} from './types.js';

export const HTML_NAMESPACE = 'http://www.w3.org/1999/xhtml';
export const SVG_NAMESPACE = 'http://www.w3.org/2000/svg';
export const XLINK_NAMESPACE = 'http://www.w3.org/1999/xlink';

const HTML_INLINE_TAGS = new Set([
  'a',
  'span',
  'em',
  'strong',
  'b',
  'i',
  'u',
  's',
  'small',
  'sub',
  'sup',
  'mark',
  'code',
  'kbd',
  'samp',
  'var',
  'cite',
  'q',
  'abbr',
  'time',
  'del',
  'ins',
  'br',
  'img',
]);

const ACTIVE_TAGS = new Set([
  'script',
  'style',
  'iframe',
  'object',
  'embed',
  'applet',
  'form',
  'input',
  'button',
  'textarea',
  'select',
  'option',
  'link',
  'meta',
  'base',
  'video',
  'audio',
  'source',
  'picture',
  'canvas',
  'portal',
  'fencedframe',
  'frame',
  'frameset',
  'template',
]);

const SUPPRESSED_TAGS = new Set(['script', 'style', 'iframe', 'object', 'embed', 'applet', 'template', 'title', 'textarea']);

const SVG_SAFE_TAGS = new Set([
  'svg',
  'g',
  'defs',
  'symbol',
  'path',
  'rect',
  'circle',
  'ellipse',
  'line',
  'polyline',
  'polygon',
  'text',
  'tspan',
  'a',
  'title',
  'desc',
  'lineargradient',
  'radialgradient',
  'stop',
  'clippath',
  'mask',
  'pattern',
  'marker',
  'use',
]);

const SVG_ACTIVE_TAGS = new Set([
  'script',
  'foreignobject',
  'image',
  'iframe',
  'object',
  'embed',
  'audio',
  'video',
  'canvas',
  'handler',
  'listener',
  'set',
  'animate',
  'animatemotion',
  'animatetransform',
]);

const SVG_NUMERIC_ATTRIBUTES = new Set([
  'x',
  'y',
  'x1',
  'y1',
  'x2',
  'y2',
  'cx',
  'cy',
  'r',
  'rx',
  'ry',
  'width',
  'height',
  'opacity',
  'fill-opacity',
  'stroke-opacity',
  'stroke-width',
  'stroke-miterlimit',
  'offset',
]);

const SVG_COLOR_ATTRIBUTES = new Set([
  'fill',
  'stroke',
  'color',
  'stop-color',
  'flood-color',
  'lighting-color',
]);

const URL_ATTRIBUTES = new Set([
  'href',
  'src',
  'xlink:href',
  'poster',
  'action',
  'formaction',
  'background',
  'cite',
  'longdesc',
  'data',
  'srcset',
]);

const MAX_ATTRIBUTE_VALUE = 1200;
const MAX_STYLE_VALUE = 600;

export interface SanitizeOptions {
  editorMaxDepth?: number;
  entryMaxDepth?: number;
  embedMaxDepth?: number;
  maxEntityLayers?: number;
}

export interface ResolvedOptions {
  editorMaxDepth: number;
  entryMaxDepth: number;
  embedMaxDepth: number;
  maxEntityLayers: number;
}

export const DEFAULT_OPTIONS: ResolvedOptions = {
  editorMaxDepth: 64,
  entryMaxDepth: 8,
  embedMaxDepth: 5,
  maxEntityLayers: 32,
};

export function resolveOptions(options: SanitizeOptions = {}): ResolvedOptions {
  return {
    editorMaxDepth: options.editorMaxDepth ?? DEFAULT_OPTIONS.editorMaxDepth,
    entryMaxDepth: options.entryMaxDepth ?? DEFAULT_OPTIONS.entryMaxDepth,
    embedMaxDepth: options.embedMaxDepth ?? DEFAULT_OPTIONS.embedMaxDepth,
    maxEntityLayers: options.maxEntityLayers ?? DEFAULT_OPTIONS.maxEntityLayers,
  };
}

interface IssueDraft {
  code: string;
  category: IssueCategory;
  severity: 'rewrite' | 'reject';
  message: string;
  suggestion: string;
  start: number;
  end: number;
  token: string;
}

interface Frame {
  name: string;
  node: SanitizedNode | null;
  svg: boolean;
  suppressed: boolean;
  transparent: boolean;
  textContainer: boolean;
}

interface BuildState {
  decoded: DecodedText;
  rawText: string;
  issues: IssueDraft[];
  frames: Frame[];
  root: SanitizedNode[];
}

export interface SanitizeResult {
  root: SanitizedNode;
  issues: AdjudicationIssue[];
  maxDepth: number;
  fingerprint: string;
}

function textNode(text: string, start: number, end: number): SanitizedNode {
  return { type: 'text', text, sourceStart: start, sourceEnd: end };
}

function elementNode(
  tag: string,
  namespace: string,
  attrs: Record<string, string>,
  children: SanitizedNode[],
  start: number,
  end: number,
): SanitizedNode {
  return { type: 'element', tag, namespace, attrs, children, sourceStart: start, sourceEnd: end };
}

function appendNode(state: BuildState, node: SanitizedNode): void {
  for (let index = state.frames.length - 1; index >= 0; index -= 1) {
    const frame = state.frames[index];
    if (frame.suppressed) return;
    if (frame.node && frame.node.type === 'element') {
      frame.node.children.push(node);
      return;
    }
    if (frame.svg && !frame.textContainer && frame.transparent) return;
  }
  state.root.push(node);
}

function appendText(state: BuildState, raw: string, start: number, end: number): void {
  const top = state.frames[state.frames.length - 1];
  if (top?.suppressed) return;
  if (top?.svg && !top.textContainer) return;
  if (raw.length === 0) return;
  appendNode(state, textNode(raw, start, end));
}

function addIssue(
  state: BuildState,
  code: string,
  category: IssueCategory,
  severity: 'rewrite' | 'reject',
  message: string,
  suggestion: string,
  start: number,
  end: number,
  token?: string,
): void {
  const safeStart = Math.max(0, Math.min(start, state.decoded.value.length));
  const safeEnd = Math.max(safeStart + 1, Math.min(Math.max(end, safeStart + 1), state.decoded.value.length));
  state.issues.push({
    code,
    category,
    severity,
    message,
    suggestion,
    start: safeStart,
    end: safeEnd,
    token: token ?? state.decoded.value.slice(safeStart, safeEnd).slice(0, 160),
  });
}

function classifySafeUrl(value: string): UrlClassification {
  return classifyUrl(value);
}

interface SanitizedAttributes {
  attrs: Record<string, string>;
  droppedHref: boolean;
}

function sanitizeAttributes(
  state: BuildState,
  tag: TagToken,
  isSvg: boolean,
  isSvgRoot: boolean,
): SanitizedAttributes {
  const attrs: Record<string, string> = {};
  const seen = new Set<string>();
  let droppedHref = false;

  for (const attribute of tag.attrs) {
    const name = attribute.name;
    const lower = attribute.lowerName;
    const rawValue = attribute.value;
    const value = decodeEntities(rawValue);
    const valueStart = attribute.valueStart;
    const valueEnd = Math.max(valueStart + 1, attribute.valueEnd);

    if (!/^[A-Za-z_:][-A-Za-z0-9_:.]*$/.test(name)) {
      addIssue(
        state,
        'ATTRIBUTE_NAME_BOUNDARY',
        'attribute-boundary',
        'rewrite',
        `属性名 ${name} 含分隔符或边界字符，浏览器可能把后续文字解释成另一个属性。`,
        '只保留 A-Z、数字、下划线与连字符组成的受控属性名，并补齐引号边界。',
        attribute.start,
        attribute.end,
        name,
      );
      continue;
    }

    const duplicateKey = lower;
    if (seen.has(duplicateKey)) {
      addIssue(
        state,
        'DUPLICATE_ATTRIBUTE',
        isSvg ? 'inline-vector' : 'attribute-boundary',
        'rewrite',
        `同一标签重复出现属性 ${name}，后一个取值会覆盖前一个，归属不确定。`,
        `删除重复的 ${name} 属性，只保留一个明确取值。`,
        attribute.start,
        attribute.end,
        name,
      );
      delete attrs[lower === 'xlink:href' ? 'href' : lower];
    }
    seen.add(duplicateKey);

    if (attribute.quoteClosed === false) {
      addIssue(
        state,
        'ATTRIBUTE_QUOTE_UNCLOSED',
        'attribute-boundary',
        'reject',
        `属性 ${name} 的引号在片段结束前没有闭合，后续正文或相邻图片替代文本可能被吞入该属性。`,
        '补全属性值右侧引号，并确保属性值内不出现未转义的引号。',
        attribute.valueStart,
        Math.min(state.decoded.value.length, attribute.valueEnd + 1),
        `${name}=${rawValue.slice(0, 80)}`,
      );
      continue;
    }

    if (attribute.quoted === null && /["'<>`]/.test(rawValue)) {
      addIssue(
        state,
        'UNQUOTED_ATTRIBUTE_ESCAPE',
        'attribute-boundary',
        'reject',
        `无引号属性 ${name} 的值含有引号或尖括号，会越过属性边界并改变相邻节点归属。`,
        '给属性值加双引号并转义值内引号；图片替代文本与链接目标都必须保持在引号内。',
        attribute.valueStart,
        attribute.valueEnd,
        rawValue.slice(0, 120),
      );
      continue;
    }

    if (lower.startsWith('on') && /^[a-z][a-z0-9_-]*$/.test(lower.slice(2))) {
      addIssue(
        state,
        'EVENT_HANDLER_ATTRIBUTE',
        isSvg ? 'inline-vector' : 'attribute-boundary',
        'reject',
        `属性 ${name} 是事件处理器，属于片段携带的可执行行为。`,
        `删除 ${name} 属性；交互只能由站点受控代码提供。`,
        attribute.start,
        attribute.end,
        name,
      );
      continue;
    }

    if (lower === 'xmlns' || lower === 'xmlns:xlink') {
      if (isSvgRoot && lower === 'xmlns' && value === SVG_NAMESPACE) {
        attrs.xmlns = SVG_NAMESPACE;
        continue;
      }
      if (lower === 'xmlns:xlink' && value === XLINK_NAMESPACE) {
        continue;
      }
      addIssue(
        state,
        'FOREIGN_NAMESPACE',
        'inline-vector',
        'reject',
        `命名空间声明 ${name}="${value}" 不是受控 SVG 命名空间。`,
        '删除外来命名空间；内嵌矢量图标只使用 SVG 命名空间。',
        attribute.start,
        attribute.end,
        `${name}=${value}`,
      );
      continue;
    }

    if (lower === 'style') {
      const style = sanitizeStyle(value);
      if (style.dangerous) {
        addIssue(
          state,
          'STYLE_ACTIVE_VECTOR',
          isSvg ? 'inline-vector' : 'attribute-boundary',
          'reject',
          `style 声明含有可加载资源或脚本向量：${style.reasons.join('；')}。`,
          '删除 url()、expression()、javascript: 与 @import；样式只保留字体、颜色和文本装饰类声明。',
          attribute.valueStart,
          attribute.valueEnd,
          value.slice(0, 160),
        );
        continue;
      }
      if (style.boundary) {
        addIssue(
          state,
          'STYLE_LAYOUT_BOUNDARY',
          'attribute-boundary',
          'rewrite',
          `style 声明越过承载容器边界：${style.reasons.join('；')}。`,
          '删除 position、inset、宽高、外边距、变换等会逃出容器或改变版面的声明。',
          attribute.valueStart,
          attribute.valueEnd,
          value.slice(0, 160),
        );
      }
      if (style.style.length > 0 && style.style.length <= MAX_STYLE_VALUE) {
        attrs.style = style.style;
      }
      continue;
    }

    if (URL_ATTRIBUTES.has(lower)) {
      if (lower === 'srcset') {
        addIssue(
          state,
          'SRCSET_RESOURCE_LIST',
          isSvg ? 'inline-vector' : 'link-protocol',
          'rewrite',
          'srcset 可同时声明多个站外资源候选，承载归属无法逐项核对。',
          '删除 srcset，改用单个站内 src 地址。',
          attribute.start,
          attribute.end,
          name,
        );
        continue;
      }
      const classification = classifySafeUrl(value);
      const isImageSource = lower === 'src' && tag.lowerName === 'img';
      const allowsLocalData = isImageSource && classification.kind === 'local-data';
      const safe = isStationUrl(classification) || allowsLocalData;
      if (!safe) {
        const dangerous = classification.kind === 'dangerous';
        if (isSvg) {
          addIssue(
            state,
            dangerous ? 'SVG_DANGEROUS_URL' : 'SVG_EXTERNAL_RESOURCE',
            'inline-vector',
            'reject',
            `内嵌矢量属性 ${name} 指向${classification.reason} ${classification.href}，可能在公开页产生外部请求或执行行为。`,
            '内嵌图标只能使用本地 #id 引用或移除该资源引用；不得引用站外图片、脚本或文档。',
            attribute.valueStart,
            attribute.valueEnd,
            value.slice(0, 160),
          );
        } else {
          addIssue(
            state,
            dangerous ? 'DANGEROUS_URL_SCHEME' : classification.kind === 'external' ? 'EXTERNAL_URL' : 'UNSUPPORTED_URL_SCHEME',
            'link-protocol',
            dangerous ? 'reject' : 'rewrite',
            `${name} 指向${classification.reason} ${classification.href}，不是可对外核定的站内目标。`,
            '改为 /species、/images 或 #锚点 形式的站内目标；异常协议与站外主机不得保留。',
            attribute.valueStart,
            attribute.valueEnd,
            value.slice(0, 160),
          );
        }
        if (lower === 'href' || lower === 'xlink:href') droppedHref = true;
        continue;
      }

      if (classification.kind === 'local-data' && !allowsLocalData) {
        addIssue(
          state,
          'DATA_URL_NOT_ALLOWED',
          'link-protocol',
          'rewrite',
          `${name} 使用 data: 内嵌文档协议，不适合作为站内链接目标。`,
          '将附件改为 /images 或 /species 下的站内路径。',
          attribute.valueStart,
          attribute.valueEnd,
          value.slice(0, 120),
        );
        continue;
      }

      const normalized = isSvg && value.startsWith('#')
        ? `#sf-${value.slice(1).replace(/[^A-Za-z0-9_-]/g, '')}`
        : value;
      attrs[lower === 'xlink:href' ? 'href' : lower] = normalized;
      if (lower === 'xlink:href') attrs.xmlns = SVG_NAMESPACE;
      continue;
    }

    if (lower === 'alt') {
      if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(value)) {
        addIssue(
          state,
          'ALT_CONTROL_BOUNDARY',
          'attribute-boundary',
          'rewrite',
          '图片替代文本含控制字符，可能使相邻节点或替代文本错位。',
          '删除替代文本中的控制字符，保持单个明确 alt 值。',
          valueStart,
          valueEnd,
          value.slice(0, 120),
        );
      }
      attrs.alt = value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, '').slice(0, 500);
      continue;
    }

    if (lower === 'title' || lower === 'role' || lower.startsWith('aria-') || lower.startsWith('data-')) {
      if (value.length > 0 && value.length <= MAX_ATTRIBUTE_VALUE) attrs[lower] = value;
      continue;
    }

    if (lower === 'class') {
      const classes = value.split(/\s+/).filter((token) => /^[A-Za-z0-9_-]+$/.test(token)).slice(0, 8);
      if (classes.length > 0) attrs.class = classes.join(' ');
      continue;
    }

    if (lower === 'id') {
      const id = value.replace(/[^A-Za-z0-9_-]/g, '');
      if (id.length > 0) attrs.id = isSvg ? `sf-${id.slice(0, 80)}` : id.slice(0, 80);
      continue;
    }

    if (['target', 'tabindex', 'focusable', 'contenteditable', 'draggable', 'spellcheck', 'form', 'usemap', 'ismap'].includes(lower)) {
      continue;
    }

    if (isSvg) {
      if (SVG_NUMERIC_ATTRIBUTES.has(lower)) {
        if (/^-?\d+(?:\.\d+)?(?:%|px)?$/.test(value)) attrs[lower] = value;
        continue;
      }
      if (SVG_COLOR_ATTRIBUTES.has(lower) || lower === 'stroke-linecap' || lower === 'stroke-linejoin' || lower === 'fill-rule' || lower === 'clip-rule' || lower === 'stroke-dasharray') {
        if (/url\(/i.test(value) && !/url\(\s*#[A-Za-z0-9_-]+\s*\)/i.test(value)) {
          addIssue(
            state,
            'SVG_EXTERNAL_PAINT',
            'inline-vector',
            'reject',
            `矢量绘制属性 ${name} 引用了站外或非本地资源。`,
            '只保留颜色值、none、currentColor 或 url(#本地id)。',
            attribute.valueStart,
            attribute.valueEnd,
            value.slice(0, 120),
          );
          continue;
        }
        attrs[lower] = value.replace(/url\(\s*#([A-Za-z0-9_-]+)\s*\)/gi, (_match, id: string) => `url(#sf-${id})`).slice(0, 200);
        continue;
      }
      if (lower === 'viewbox') {
        if (/^[-0-9.,\s]+$/.test(value) && value.length <= 200) attrs.viewBox = value;
        continue;
      }
      if (lower === 'd' || lower === 'points') {
        if (/^[MmLlHhVvCcSsQqTtAaZz0-9.,\s+-]+$/.test(value) && value.length <= 3000) attrs[lower] = value;
        continue;
      }
      if (lower === 'transform') {
        if (/^[a-zA-Z0-9(),.\s+-]+$/.test(value) && value.length <= 400) attrs.transform = value;
        continue;
      }
      if (['fill-rule', 'clip-rule', 'stroke-linecap', 'stroke-linejoin'].includes(lower)) {
        attrs[lower] = value.slice(0, 80);
        continue;
      }
      continue;
    }

    if (lower === 'width' || lower === 'height') {
      if (/^\d+(?:\.\d+)?(?:%|px)?$/.test(value) || value === 'auto') attrs[lower] = value;
      continue;
    }

    if (lower === 'loading' || lower === 'decoding') {
      if (/^[a-z-]+$/i.test(value)) attrs[lower] = value;
    }
  }

  return { attrs, droppedHref };
}

function isSvgContext(state: BuildState): boolean {
  return state.frames.some((frame) => frame.svg);
}

function currentSvgTextContainer(state: BuildState): boolean {
  const top = state.frames[state.frames.length - 1];
  return Boolean(top?.svg && top.textContainer);
}

function openFrame(state: BuildState, frame: Frame): void {
  state.frames.push(frame);
}

function closeFrame(state: BuildState, tag: TagToken): void {
  const matchIndex = findFrame(state.frames, tag.lowerName);
  if (matchIndex < 0) {
    addIssue(
      state,
      'STRAY_CLOSING_TAG',
      'text-attribution',
      'rewrite',
      `片段出现没有对应开始标记的 </${tag.name}>；若直接拼接，后续可见文字可能被并入相邻片段节点。`,
      `删除孤立的 </${tag.name}>，或在片段内部补齐对应的开始标记。`,
      tag.start,
      tag.end,
      tag.raw,
    );
    return;
  }

  const crossed = state.frames.slice(matchIndex + 1);
  if (crossed.some((frame) => !frame.transparent && !frame.suppressed && frame.node !== null)) {
    addIssue(
      state,
      'MISNESTED_CLOSING_TAG',
      'text-attribution',
      'rewrite',
      `闭合标记 </${tag.name}> 跨越了仍打开的可见元素，节点归属与片段边界不一致。`,
      `按嵌套顺序先闭合内层元素，再闭合 ${tag.name}；不要把相邻片段的结束标记带进本片段。`,
      tag.start,
      tag.end,
      tag.raw,
    );
  }
  state.frames.length = matchIndex;
}

function findFrame(frames: Frame[], lowerName: string): number {
  for (let index = frames.length - 1; index >= 0; index -= 1) {
    if (frames[index].name === lowerName) return index;
  }
  return -1;
}

function handleOpenTag(state: BuildState, tag: TagToken): void {
  const lower = tag.lowerName;
  const svg = isSvgContext(state);

  if (tag.malformedName) {
    addIssue(
      state,
      'MALFORMED_TAG_NAME',
      isSvgContext(state) ? 'inline-vector' : 'attribute-boundary',
      'rewrite',
      `标签名 ${tag.name || '(空)'} 不符合受控标记名称边界。`,
      '改用受控的行内标签名；删除尖括号后的异常字符。',
      tag.start,
      tag.end,
      tag.raw.slice(0, 160),
    );
  }

  if (tag.quoteUnclosed) {
    addIssue(
      state,
      'TAG_QUOTE_UNCLOSED',
      'attribute-boundary',
      'reject',
      `标签 <${tag.name}> 的属性引号没有闭合，后续正文可能被吞入属性值。`,
      '补齐属性值引号；若片段被截断，请在提交前补全该标签。',
      tag.start,
      tag.end,
      tag.raw.slice(0, 160),
    );
    return;
  }

  if (svg) {
    if (lower === 'svg') {
      addIssue(
        state,
        'NESTED_SVG_ROOT',
        'inline-vector',
        'rewrite',
        '内嵌矢量根中又出现 <svg>，命名空间根归属不确定。',
        '一个图标只保留一个 svg 根。',
        tag.start,
        tag.end,
        tag.raw.slice(0, 120),
      );
    }
    if (SVG_ACTIVE_TAGS.has(lower)) {
      addIssue(
        state,
        lower === 'script' ? 'SVG_SCRIPT_TAG' : 'SVG_ACTIVE_CONTENT',
        'inline-vector',
        'reject',
        `内嵌矢量包含 <${tag.name}> 活动或外部内容元素，不能承载在公开条目中。`,
        '删除 script、foreignObject、image、动画或外部引用元素；图标只保留 path/circle/rect 等静态形状。',
        tag.start,
        tag.end,
        tag.raw.slice(0, 160),
      );
      if (!tag.selfClosing) openFrame(state, { name: lower, node: null, svg: true, suppressed: true, transparent: false, textContainer: false });
      return;
    }

    if (!SVG_SAFE_TAGS.has(lower)) {
      addIssue(
        state,
        'SVG_UNKNOWN_ELEMENT',
        'inline-vector',
        'rewrite',
        `内嵌矢量包含受控词表之外的 <${tag.name}> 元素。`,
        '改用受控 SVG 形状；未知元素请退回志愿者改写。',
        tag.start,
        tag.end,
        tag.raw.slice(0, 120),
      );
      if (!tag.selfClosing) {
        openFrame(state, {
          name: lower,
          node: null,
          svg: true,
          suppressed: false,
          transparent: true,
          textContainer: currentSvgTextContainer(state),
        });
      }
      return;
    }

    const isSvgRoot = false;
    const sanitized = sanitizeAttributes(state, tag, true, isSvgRoot);
    if (tag.selfClosing) {
      appendNode(state, elementNode(lower, SVG_NAMESPACE, sanitized.attrs, [], tag.start, tag.end));
      return;
    }
    const node = elementNode(lower, SVG_NAMESPACE, sanitized.attrs, [], tag.start, tag.end);
    appendNode(state, node);
    openFrame(state, {
      name: lower,
      node,
      svg: true,
      suppressed: false,
      transparent: false,
      textContainer: lower === 'text' || lower === 'tspan' || currentSvgTextContainer(state),
    });
    return;
  }

  if (ACTIVE_TAGS.has(lower)) {
    addIssue(
      state,
      lower === 'script' ? 'SCRIPT_TAG' : 'ACTIVE_ELEMENT',
      'attribute-boundary',
      'reject',
      `片段包含活动或外部内容元素 <${tag.name}>，不得进入任何对外承载位置。`,
      `删除 <${tag.name}> 元素及其内容；如需表达图形，请使用受控内嵌 SVG 图标或站内图片。`,
      tag.start,
      tag.end,
      tag.raw.slice(0, 160),
    );
    if (!tag.selfClosing && SUPPRESSED_TAGS.has(lower)) {
      openFrame(state, { name: lower, node: null, svg: false, suppressed: true, transparent: false, textContainer: false });
    }
    return;
  }

  if (lower === 'svg') {
    const sanitized = sanitizeAttributes(state, tag, true, true);
    maybeTagBoundaryIssues(state, tag);
    if (tag.selfClosing) {
      appendNode(state, elementNode('svg', SVG_NAMESPACE, sanitized.attrs, [], tag.start, tag.end));
      return;
    }
    const node = elementNode('svg', SVG_NAMESPACE, sanitized.attrs, [], tag.start, tag.end);
    appendNode(state, node);
    openFrame(state, { name: 'svg', node, svg: true, suppressed: false, transparent: false, textContainer: false });
    return;
  }

  if (!HTML_INLINE_TAGS.has(lower)) {
    addIssue(
      state,
      'UNAPPROVED_INLINE_ELEMENT',
      'attribute-boundary',
      'rewrite',
      `片段包含受控行内词表之外的 <${tag.name}> 元素，节点归属不能由简介语义保证。`,
      '改用 span/em/strong/a/img 等受控行内标记，或把块级结构拆回纯文本。',
      tag.start,
      tag.end,
      tag.raw.slice(0, 160),
    );
    if (!tag.selfClosing) {
      openFrame(state, { name: lower, node: null, svg: false, suppressed: false, transparent: true, textContainer: false });
    }
    return;
  }

  maybeTagBoundaryIssues(state, tag);
  const sanitized = sanitizeAttributes(state, tag, false, false);
  const attrs = sanitized.attrs;
  if (lower === 'img') {
    if (!('alt' in attrs)) attrs.alt = '';
    appendNode(state, elementNode('img', HTML_NAMESPACE, attrs, [], tag.start, tag.end));
    return;
  }
  if (lower === 'br') {
    appendNode(state, elementNode('br', HTML_NAMESPACE, attrs, [], tag.start, tag.end));
    return;
  }
  if (tag.selfClosing) {
    appendNode(state, elementNode(lower, HTML_NAMESPACE, attrs, [], tag.start, tag.end));
    return;
  }
  const node = elementNode(lower, HTML_NAMESPACE, attrs, [], tag.start, tag.end);
  appendNode(state, node);
  openFrame(state, { name: lower, node, svg: false, suppressed: false, transparent: false, textContainer: false });
}

function maybeTagBoundaryIssues(state: BuildState, tag: TagToken): void {
  if (tag.raw.includes('\u0000')) {
    addIssue(
      state,
      'CONTROL_CHARACTER_IN_TAG',
      isSvgContext(state) ? 'inline-vector' : 'attribute-boundary',
      'rewrite',
      '标签内包含 NUL 控制字符，浏览器与序列化器可能给出不同节点边界。',
      '删除标签内的控制字符，重新提交纯 UTF-8 文本。',
      tag.start,
      tag.end,
      tag.raw.slice(0, 160),
    );
  }
}

function handleText(state: BuildState, token: Extract<MarkupToken, { type: 'text' }>): void {
  const top = state.frames[state.frames.length - 1];
  if (top?.suppressed) return;
  let value = token.raw;
  if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(value)) {
    addIssue(
      state,
      'CONTROL_CHARACTER_IN_TEXT',
      'attribute-boundary',
      'rewrite',
      '可见文字包含控制字符，复制到相邻承载位时可能产生节点边界差异。',
      '删除控制字符后重新提交该片段。',
      token.start,
      token.end,
      value.slice(0, 120),
    );
    value = value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, '');
  }
  if (looksLikeInjectedAttribute(value) || /(?:javascript|vbscript)\s*:|data\s*:\s*text\/html/i.test(value)) {
    addIssue(
      state,
      'ATTRIBUTE_TEXT_OVERFLOW',
      'attribute-boundary',
      'rewrite',
      '正文中出现了类似属性赋值的文字，可能是属性边界提前结束后的残留。',
      '检查前一个标签的引号与尖括号边界；被截断的属性请补全或整段退回。',
      token.start,
      token.end,
      value.slice(0, 120),
    );
  }
  if (top?.svg && top.textContainer) {
    appendText(state, value, token.start, token.end);
  } else if (!top?.svg) {
    appendText(state, value, token.start, token.end);
  }
}

function finalizeIssues(state: BuildState): AdjudicationIssue[] {
  const seen = new Set<string>();
  const issues: AdjudicationIssue[] = [];
  const sorted = [...state.issues].sort((left, right) => left.start - right.start || left.code.localeCompare(right.code));
  for (const draft of sorted) {
    const rawRange = rawRangeForSpan(state.decoded, draft.start, draft.end);
    const token = state.rawText.slice(rawRange.start, rawRange.end).slice(0, 160) || draft.token;
    const key = `${draft.code}:${rawRange.start}:${rawRange.end}:${draft.category}`;
    if (seen.has(key)) continue;
    seen.add(key);
    issues.push({
      code: draft.code,
      category: draft.category,
      severity: draft.severity,
      message: draft.message,
      suggestion: draft.suggestion,
      location: makeLocation(state.rawText, rawRange.start, rawRange.end, token),
      evidence: state.rawText.slice(Math.max(0, rawRange.start - 24), Math.min(state.rawText.length, rawRange.end + 24)),
    });
  }
  return issues;
}

function maxDepthOf(node: SanitizedNode, depth = 0): number {
  if (node.type === 'text') return depth;
  let max = depth;
  for (const child of node.children) {
    max = Math.max(max, maxDepthOf(child, depth + 1));
  }
  return max;
}

export function sanitizeFragment(rawText: string, options: SanitizeOptions = {}): SanitizeResult {
  const resolved = resolveOptions(options);
  const decoded = decodeEntitiesDeep(rawText, resolved.maxEntityLayers);
  const state: BuildState = {
    decoded,
    rawText,
    issues: [],
    frames: [],
    root: [],
  };

  if (decoded.residual) {
    addIssue(
      state,
      'ENTITY_DEPTH_EXCEEDED',
      'attribute-boundary',
      'reject',
      `实体编码超过 ${resolved.maxEntityLayers} 层后仍未稳定，无法保证解码后的节点边界与可见文字归属。`,
      '把片段恢复为单层实体编码或直接使用 UTF-8 原文，避免多层叠加编码。',
      0,
      Math.max(1, rawText.length),
      rawText.slice(0, 160),
    );
  }

  for (const token of tokenize(decoded.value)) {
    if (token.type === 'text') {
      handleText(state, token);
      continue;
    }
    if (token.kind === 'open') {
      handleOpenTag(state, token);
      continue;
    }
    if (token.kind === 'close') {
      closeFrame(state, token);
      continue;
    }
    if (token.kind === 'comment' || token.kind === 'doctype' || token.kind === 'cdata' || token.kind === 'processing') {
      const suspicious = /(?:script|on[a-z]+\s*=|javascript\s*:|foreignobject)/i.test(token.raw);
      if (suspicious) {
        addIssue(
          state,
          'SUSPICIOUS_DECLARATION',
          token.kind === 'cdata' ? 'inline-vector' : 'attribute-boundary',
          'rewrite',
          `声明或注释中夹带活动内容线索：${token.raw.slice(0, 80)}。`,
          '删除注释/声明中的脚本、事件属性或外来内容；公开片段只保留可见行内标记。',
          token.start,
          token.end,
          token.raw.slice(0, 160),
        );
      }
    }
  }

  const wrapper = elementNode('span', HTML_NAMESPACE, { class: 'fragment-content' }, state.root, 0, rawText.length);
  const issues = finalizeIssues(state);
  const maxDepth = maxDepthOf(wrapper);
  const fingerprint = stableFingerprint(
    `${rawText}\u0000${maxDepth}\u0000${issues.map((issue) => `${issue.code}:${issue.location.offsetStart}:${issue.severity}`).join(',')}`,
  );
  return { root: wrapper, issues, maxDepth, fingerprint };
}

export function verdictFromIssues(issues: AdjudicationIssue[]): Verdict {
  if (issues.some((issue) => issue.severity === 'reject')) return 'reject';
  if (issues.length > 0) return 'rewrite';
  return 'release';
}

function cloneAttributes(attrs: Record<string, string>): Record<string, string> {
  return { ...attrs };
}

interface TransformState {
  applicable: boolean;
  flattened: boolean;
  reason: string;
}

function collectSvgText(node: SanitizedNode): SanitizedNode[] {
  if (node.type === 'text') return [{ ...node }];
  if (node.tag === 'title' || node.tag === 'desc') return [];
  const children = node.children.flatMap(collectSvgText);
  if (node.tag === 'a' && typeof node.attrs.href === 'string') {
    return [{
      type: 'element',
      tag: 'a',
      namespace: HTML_NAMESPACE,
      attrs: { href: node.attrs.href },
      children,
      sourceStart: node.sourceStart,
      sourceEnd: node.sourceEnd,
    }];
  }
  return children;
}

function transformNode(
  node: SanitizedNode,
  depth: number,
  placement: Placement,
  limit: number,
  strict: boolean,
  state: TransformState,
): SanitizedNode[] {
  if (node.type === 'text') {
    return [{ ...node }];
  }

  if ((placement === 'embed' || strict) && node.tag === 'svg') {
    state.applicable = false;
    state.flattened = true;
    state.reason = strict ? '退回片段不进入承载位置，仅保留安全文字' : '识别键嵌入容器不支持内嵌矢量图标';
    return collectSvgText(node);
  }

  if ((placement === 'embed' || strict) && typeof node.attrs.style === 'string') {
    state.applicable = false;
    state.flattened = true;
    if (!state.reason) state.reason = '识别键嵌入容器不保留片段内联样式';
  }

  if (depth > limit) {
    state.applicable = false;
    state.flattened = true;
    if (!state.reason) state.reason = `内层标记深度超过该位置上限 ${limit}`;
    if (node.tag === 'img' || node.tag === 'br') {
      return [cloneElement(node, [], placement, strict)];
    }
    return node.children.flatMap((child) => transformNode(child, depth, placement, limit, strict, state));
  }

  const children = node.children.flatMap((child) => transformNode(child, depth + 1, placement, limit, strict, state));
  return [cloneElement(node, children, placement, strict)];
}

function cloneElement(
  node: Extract<SanitizedNode, { type: 'element' }>,
  children: SanitizedNode[],
  placement: Placement,
  strict: boolean,
): SanitizedNode {
  const attrs = cloneAttributes(node.attrs);
  if (placement === 'embed' || strict) {
    delete attrs.style;
    delete attrs.class;
    delete attrs.id;
  }
  if (node.tag === 'svg') {
    attrs.xmlns = SVG_NAMESPACE;
  }
  return {
    type: 'element',
    tag: node.tag,
    namespace: node.namespace,
    attrs,
    children,
    sourceStart: node.sourceStart,
    sourceEnd: node.sourceEnd,
  };
}

export function placementLimit(placement: Placement, options: ResolvedOptions): number {
  if (placement === 'editor') return options.editorMaxDepth;
  if (placement === 'entry') return options.entryMaxDepth;
  return options.embedMaxDepth;
}

export function renderPlacement(
  root: SanitizedNode,
  placement: Placement,
  options: ResolvedOptions,
  verdict: Verdict,
): { root: SanitizedNode; applicable: boolean; reason: string; flattened: boolean; maxDepth: number } {
  const limit = placementLimit(placement, options);
  const strict = verdict === 'reject';
  const state: TransformState = {
    applicable: verdict !== 'reject',
    flattened: false,
    reason: '',
  };
  const children = root.type === 'element'
    ? root.children.flatMap((child) => transformNode(child, 1, placement, limit, strict, state))
    : [];
  const transformed: SanitizedNode = {
    type: 'element',
    tag: 'span',
    namespace: HTML_NAMESPACE,
    attrs: { class: 'fragment-content', 'data-placement': placement },
    children,
    sourceStart: 0,
    sourceEnd: root.type === 'element' ? root.sourceEnd : 0,
  };
  const maxDepth = maxDepthOf(root);
  if (!state.applicable && state.reason.length === 0) {
    state.reason = verdict === 'reject' ? '片段已被退回，不进入公开承载位置' : `内层标记深度超过该位置上限 ${limit}`;
  }
  if (state.applicable && state.reason.length === 0) {
    state.reason = placement === 'editor'
      ? '编辑端预览支持受控行内标记、站内链接、图片与内嵌矢量'
      : placement === 'entry'
        ? '发布页条目正文支持受控行内标记、站内链接、图片与内嵌矢量'
        : '识别键说明嵌入容器支持文字、强调、站内链接与图片替代文本';
  }
  return { root: transformed, applicable: state.applicable, reason: state.reason, flattened: state.flattened, maxDepth };
}

export function visibleTextOf(node: SanitizedNode): string {
  if (node.type === 'text') return node.text;
  return node.children.map(visibleTextOf).join('');
}

export function imageAltsOf(node: SanitizedNode, out: string[] = []): string[] {
  if (node.type === 'element') {
    if (node.tag === 'img') out.push(node.attrs.alt ?? '');
    for (const child of node.children) imageAltsOf(child, out);
  }
  return out;
}

export function linkTargetsOf(node: SanitizedNode, out: string[] = []): string[] {
  if (node.type === 'element') {
    if (node.tag === 'a' && typeof node.attrs.href === 'string') out.push(node.attrs.href);
    for (const child of node.children) linkTargetsOf(child, out);
  }
  return out;
}

export function countElementDepth(node: SanitizedNode): number {
  return maxDepthOf(node);
}
