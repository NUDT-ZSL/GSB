import { countShapeTags, parseMathExpression, shapeVisibleText } from './math.js';
import type {
  CaptionDocument,
  FormulaShape,
  SerializedNode,
  SvgRootInfo,
  MathRootInfo,
} from './types.js';

export const HTML_NAMESPACE = 'http://www.w3.org/1999/xhtml';
export const SVG_NAMESPACE = 'http://www.w3.org/2000/svg';
export const MATH_NAMESPACE = 'http://www.w3.org/1998/Math/MathML';

export interface MathRange {
  start: number;
  end: number;
  contentStart: number;
  contentEnd: number;
  delimiter: string;
  display: boolean;
  content: string;
  closed: boolean;
}

export interface AttributeMatch {
  name: string;
  lowerName: string;
  prefix: string;
  localName: string;
  value: string;
  start: number;
  end: number;
  valueStart: number;
  valueEnd: number;
}

export interface TagMatch {
  raw: string;
  start: number;
  end: number;
  name: string;
  lowerName: string;
  prefix: string;
  localName: string;
  isClosing: boolean;
  hasXmlns: boolean;
  xmlnsValue: string;
  attributes: AttributeMatch[];
}

export function findMathRanges(text: string): MathRange[] {
  const ranges: MathRange[] = [];
  let index = 0;
  while (index < text.length) {
    if (text[index] === '\\' && text[index + 1] === '$') {
      index += 2;
      continue;
    }

    const displayDollar = text.startsWith('$$', index);
    if (displayDollar) {
      const close = text.indexOf('$$', index + 2);
      if (close >= 0) {
        ranges.push(makeRange(text, index, close + 2, index + 2, close, '$$', true, text.slice(index + 2, close), true));
        index = close + 2;
        continue;
      }
      ranges.push(makeRange(text, index, text.length, index + 2, text.length, '$$', true, text.slice(index + 2), false));
      break;
    }

    if (text.startsWith('\\(', index)) {
      const close = text.indexOf('\\)', index + 2);
      if (close >= 0) {
        ranges.push(makeRange(text, index, close + 2, index + 2, close, '\\(', false, text.slice(index + 2, close), true));
        index = close + 2;
        continue;
      }
      ranges.push(makeRange(text, index, text.length, index + 2, text.length, '\\(', false, text.slice(index + 2), false));
      break;
    }

    if (text.startsWith('\\[', index)) {
      const close = text.indexOf('\\]', index + 2);
      if (close >= 0) {
        ranges.push(makeRange(text, index, close + 2, index + 2, close, '\\[', true, text.slice(index + 2, close), true));
        index = close + 2;
        continue;
      }
      ranges.push(makeRange(text, index, text.length, index + 2, text.length, '\\[', true, text.slice(index + 2), false));
      break;
    }

    if (text[index] === '$') {
      let close = -1;
      for (let cursor = index + 1; cursor < text.length; cursor += 1) {
        if (text[cursor] === '\\' && text[cursor + 1] === '$') {
          cursor += 1;
          continue;
        }
        if (text[cursor] === '$') {
          close = cursor;
          break;
        }
      }
      if (close >= 0) {
        ranges.push(makeRange(text, index, close + 1, index + 1, close, '$', false, text.slice(index + 1, close), true));
        index = close + 1;
        continue;
      }
      ranges.push(makeRange(text, index, text.length, index + 1, text.length, '$', false, text.slice(index + 1), false));
      break;
    }
    index += 1;
  }
  return ranges;
}

function makeRange(
  text: string,
  start: number,
  end: number,
  contentStart: number,
  contentEnd: number,
  delimiter: string,
  display: boolean,
  content: string,
  closed: boolean,
): MathRange {
  void text;
  return { start, end, contentStart, contentEnd, delimiter, display, content, closed };
}

export function findTags(text: string): TagMatch[] {
  const tags: TagMatch[] = [];
  for (let index = 0; index < text.length; index += 1) {
    if (text[index] !== '<') continue;
    let end = -1;
    let quoted: string | null = null;
    for (let cursor = index + 1; cursor < text.length; cursor += 1) {
      const char = text[cursor];
      if (quoted) {
        if (char === quoted && text[cursor - 1] !== '\\') quoted = null;
      } else if (char === '"' || char === "'") {
        quoted = char;
      } else if (char === '>') {
        end = cursor;
        break;
      }
    }
    if (end < 0) end = text.length - 1;
    const raw = text.slice(index, end + 1);
    const inner = raw.slice(1, raw.endsWith('>') ? -1 : undefined);
    const nameMatch = /^\/?\s*([A-Za-z_][\w:.-]*)/.exec(inner);
    if (!nameMatch) {
      index = end;
      continue;
    }
    const name = nameMatch[1];
    const colon = name.indexOf(':');
    const prefix = colon >= 0 ? name.slice(0, colon) : '';
    const localName = colon >= 0 ? name.slice(colon + 1) : name;
    const attributes = parseAttributes(inner, index + 1 + nameMatch.index + nameMatch[0].length);
    const xmlnsAttr = attributes.find((attribute) => attribute.lowerName === 'xmlns' || attribute.lowerName === `xmlns:${prefix.toLowerCase()}`);
    tags.push({
      raw,
      start: index,
      end: end + 1,
      name,
      lowerName: name.toLowerCase(),
      prefix,
      localName: localName.toLowerCase(),
      isClosing: inner.trimStart().startsWith('/'),
      hasXmlns: attributes.some((attribute) => attribute.lowerName === 'xmlns' || attribute.lowerName.startsWith('xmlns:')),
      xmlnsValue: xmlnsAttr?.value ?? '',
      attributes,
    });
    index = end;
  }
  return tags;
}

function parseAttributes(inner: string, searchStart: number): AttributeMatch[] {
  const attributes: AttributeMatch[] = [];
  const pattern = /([A-Za-z_:][-A-Za-z0-9_:.]*)(\s*=\s*)("([^"]*)"|'([^']*)'|[^\s>]+)?/g;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(inner)) !== null) {
    const name = match[1];
    const valueGroup = match[3];
    const quotedValue = match[4] ?? match[5];
    const bareValue = match[6];
    const value = decodeEntities(quotedValue ?? bareValue ?? '');
    const nameStartInInner = match.index;
    const nameStart = searchStart + nameStartInInner;
    const equalsLength = match[2]?.length ?? 0;
    const valueStartInMatch = match[0].indexOf(valueGroup ?? '');
    const valueStart = valueGroup ? searchStart + nameStartInInner + valueStartInMatch + (valueGroup.startsWith('"') || valueGroup.startsWith("'") ? 1 : 0) : nameStart + name.length + equalsLength;
    attributes.push({
      name,
      lowerName: name.toLowerCase(),
      prefix: name.includes(':') ? name.slice(0, name.indexOf(':')).toLowerCase() : '',
      localName: name.includes(':') ? name.slice(name.indexOf(':') + 1).toLowerCase() : name.toLowerCase(),
      value,
      start: nameStart,
      end: nameStart + name.length,
      valueStart,
      valueEnd: valueStart + value.length,
    });
  }
  return attributes;
}

export function decodeEntities(value: string): string {
  return value
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&nbsp;/g, '\u00a0');
}

export type UrlSafety =
  | { kind: 'station'; href: string }
  | { kind: 'relative'; href: string }
  | { kind: 'local-http'; href: string; scheme: string }
  | { kind: 'external'; href: string }
  | { kind: 'dangerous'; href: string; scheme: string }
  | { kind: 'unsupported'; href: string; scheme: string };

export function classifyUrl(rawUrl: string): UrlSafety {
  const href = decodeEntities(rawUrl.trim().replace(/^[\s<]+|[\s>]+$/g, ''));
  const schemeMatch = /^([a-zA-Z][a-zA-Z0-9+.-]*):/.exec(href);
  const scheme = schemeMatch?.[1].toLowerCase() ?? '';
  if (scheme === 'javascript' || scheme === 'vbscript') return { kind: 'dangerous', href, scheme };
  if (scheme === 'data') {
    if (/^data:image\/(png|jpeg|gif|webp|svg\+xml);/i.test(href)) return { kind: 'unsupported', href, scheme };
    return { kind: 'dangerous', href, scheme };
  }
  if (scheme === 'http' || scheme === 'https') {
    try {
      const url = new URL(href);
      if (url.hostname === '127.0.0.1' || url.hostname === 'localhost' || url.hostname === '[::1]') {
        return { kind: 'local-http', href, scheme };
      }
    } catch {
      return { kind: 'external', href };
    }
    return { kind: 'external', href };
  }
  if (href.startsWith('//')) return { kind: 'external', href };
  if (scheme && scheme !== 'file') return { kind: 'unsupported', href, scheme };
  if (href.startsWith('/')) return { kind: 'station', href };
  return { kind: 'relative', href: `/${href.replace(/^\.\//, '')}` };
}

export function isSafeStationUrl(rawUrl: string): boolean {
  const classification = classifyUrl(rawUrl);
  return classification.kind === 'station' || classification.kind === 'relative' || classification.kind === 'local-http';
}

function shapeToNode(shape: FormulaShape): SerializedNode {
  return {
    nodeType: 'element',
    tag: shape.tag,
    namespace: MATH_NAMESPACE,
    attrs: {},
    children: shape.text !== undefined
      ? [{ nodeType: 'text' as const, text: shape.text }]
      : (shape.children ?? []).map(shapeToNode),
  };
}

function svgMarkerNode(
  shapeName: string,
  markerId: string,
  label: string,
): { node: Extract<SerializedNode, { nodeType: 'element' }>; info: SvgRootInfo } {
  const commonAttrs: Record<string, string> = {
    xmlns: SVG_NAMESPACE,
    viewBox: '0 0 96 56',
    role: 'img',
    'aria-label': label,
    'data-marker-shape': shapeName,
    'data-marker-id': markerId,
    focusable: 'false',
    class: `inline-figure-marker marker-${shapeName}`,
  };
  const children: SerializedNode[] = [{ nodeType: 'element', tag: 'rect', namespace: SVG_NAMESPACE, attrs: { x: '1', y: '1', width: '94', height: '54', rx: '6', class: 'marker-frame' }, children: [] }];
  if (shapeName === 'chart') {
    children.push(
      svgEl('path', { d: 'M8 44 L24 34 L38 39 L54 20 L70 27 L88 10', class: 'marker-line' }),
      svgEl('circle', { cx: '54', cy: '20', r: '3.5', class: 'marker-dot' }),
      svgEl('line', { x1: '8', y1: '48', x2: '88', y2: '48', class: 'marker-axis' }),
    );
  } else if (shapeName === 'map') {
    children.push(
      svgEl('path', { d: 'M10 12 C28 4 38 20 52 16 S78 8 88 22', class: 'marker-line' }),
      svgEl('path', { d: 'M12 44 C30 34 42 48 58 40 S78 34 88 42', class: 'marker-line muted' }),
      svgEl('circle', { cx: '48', cy: '28', r: '5', class: 'marker-dot' }),
      svgEl('circle', { cx: '48', cy: '28', r: '10', class: 'marker-ring' }),
    );
  } else if (shapeName === 'section') {
    children.push(
      svgEl('path', { d: 'M8 42 L20 30 L32 34 L46 18 L60 28 L74 14 L88 38 L88 50 L8 50 Z', class: 'marker-fill' }),
      svgEl('line', { x1: '8', y1: '42', x2: '88', y2: '42', class: 'marker-axis' }),
      svgEl('line', { x1: '46', y1: '18', x2: '46', y2: '50', class: 'marker-guide' }),
    );
  } else {
    children.push(
      svgEl('rect', { x: '14', y: '12', width: '24', height: '32', rx: '3', class: 'marker-fill' }),
      svgEl('rect', { x: '50', y: '18', width: '32', height: '20', rx: '3', class: 'marker-line' }),
      svgEl('line', { x1: '20', y1: '22', x2: '32', y2: '22', class: 'marker-axis' }),
      svgEl('line', { x1: '20', y1: '30', x2: '32', y2: '30', class: 'marker-axis' }),
    );
  }
  const node: SerializedNode = { nodeType: 'element', tag: 'svg', namespace: SVG_NAMESPACE, attrs: commonAttrs, children };
  return {
    node,
    info: { id: `svg-${markerId}`, index: 0, namespace: SVG_NAMESPACE, shape: shapeName, label, start: 0, end: 0 },
  };
}

function svgEl(tag: string, attrs: Record<string, string>): SerializedNode {
  return { nodeType: 'element', tag, namespace: SVG_NAMESPACE, attrs, children: [] };
}

interface InlineToken {
  start: number;
  end: number;
  node: SerializedNode;
  math?: MathRootInfo;
  svg?: SvgRootInfo;
}

const SVG_MARKER_PATTERN = /\[\[svg:(?<shape>[a-z-]+):(?<id>[A-Za-z0-9_-]+)\|(?<label>[^\]]+)\]\]/g;
const MARKDOWN_LINK_PATTERN = /\[([^\]\n]+)\]\(([^)\s]+)(?:\s+["'][^"']*["'])?\)/g;
const BOLD_PATTERN = /\*\*([^*\n]+)\*\*/g;
const CODE_PATTERN = /`([^`\n]+)`/g;

export function parseCaptionDocument(text: string): CaptionDocument {
  const mathRanges = findMathRanges(text).filter((range) => range.closed);
  const tokens: InlineToken[] = [];
  const mathRoots: MathRootInfo[] = [];
  const svgRoots: SvgRootInfo[] = [];

  mathRanges.forEach((range, index) => {
    const shape = parseMathExpression(range.content);
    const visibleText = shapeVisibleText(shape);
    const mathNode: SerializedNode = {
      nodeType: 'element',
      tag: 'math',
      namespace: MATH_NAMESPACE,
      attrs: {
        display: range.display ? 'block' : 'inline',
        'data-math-index': String(index),
        'data-boundary-start': String(range.start),
        'data-boundary-end': String(range.end),
        'aria-label': `数学公式 ${index + 1}`,
      },
      children: [shapeToNode(shape)],
    };
    const info: MathRootInfo = {
      id: `math-${index + 1}`,
      index,
      display: range.display,
      namespace: MATH_NAMESPACE,
      start: range.start,
      end: range.end,
      delimiter: range.delimiter,
      shape,
      visibleText,
      fractionCount: countShapeTags(shape, 'mfrac'),
      superscriptCount: countShapeTags(shape, 'msup'),
      subscriptCount: countShapeTags(shape, 'msub'),
    };
    mathRoots.push(info);
    tokens.push({ start: range.start, end: range.end, node: mathNode, math: info });
  });

  for (const match of text.matchAll(SVG_MARKER_PATTERN)) {
    const groups = match.groups ?? {};
    const built = svgMarkerNode(groups.shape ?? 'marker', groups.id ?? 'figure', groups.label ?? '图版标记');
    const info = { ...built.info, index: svgRoots.length, start: match.index ?? 0, end: (match.index ?? 0) + match[0].length };
    built.node.attrs['data-svg-index'] = String(info.index);
    svgRoots.push(info);
    tokens.push({ start: match.index ?? 0, end: (match.index ?? 0) + match[0].length, node: built.node, svg: info });
  }

  for (const match of text.matchAll(MARKDOWN_LINK_PATTERN)) {
    const label = match[1];
    const rawHref = match[2];
    const classification = classifyUrl(rawHref);
    const safeHref = classification.kind === 'station' || classification.kind === 'relative' || classification.kind === 'local-http'
      ? classification.href
      : '';
    const node: SerializedNode = safeHref
      ? {
          nodeType: 'element',
          tag: 'a',
          namespace: HTML_NAMESPACE,
          attrs: { href: safeHref, class: 'station-link', 'data-link-kind': classification.kind, rel: 'noopener' },
          children: [{ nodeType: 'text', text: label }],
        }
      : { nodeType: 'text', text: `${label}（未放行链接：${rawHref}）` };
    tokens.push({ start: match.index ?? 0, end: (match.index ?? 0) + match[0].length, node });
  }

  for (const pattern of [BOLD_PATTERN, CODE_PATTERN]) {
    for (const match of text.matchAll(pattern)) {
      const tag = pattern === BOLD_PATTERN ? 'strong' : 'code';
      tokens.push({
        start: match.index ?? 0,
        end: (match.index ?? 0) + match[0].length,
        node: { nodeType: 'element', tag, namespace: HTML_NAMESPACE, attrs: { class: `caption-${tag}` }, children: [{ nodeType: 'text', text: match[1] }] },
      });
    }
  }

  tokens.sort((left, right) => left.start - right.start || right.end - left.end);
  const uniqueTokens: InlineToken[] = [];
  for (const token of tokens) {
    const previous = uniqueTokens[uniqueTokens.length - 1];
    if (!previous || token.start >= previous.end) uniqueTokens.push(token);
  }

  const blockRanges = splitBlocksWithOffsets(text);
  const blocks = blockRanges.map((range, blockIndex) => {
    const blockText = text.slice(range.start, range.end);
    const blockStart = range.start;
    const inlineNodes = renderInlineRange(blockText, blockStart, uniqueTokens);
    const onlyDisplayMath = inlineNodes.length === 1 && inlineNodes[0].nodeType === 'element' && inlineNodes[0].tag === 'math' && inlineNodes[0].attrs.display === 'block';
    if (onlyDisplayMath) {
      return { node: inlineNodes[0], paragraph: false };
    }
    return {
      node: {
        nodeType: 'element' as const,
        tag: 'p',
        namespace: HTML_NAMESPACE,
        attrs: { class: 'caption-paragraph', 'data-block-index': String(blockIndex) },
        children: inlineNodes,
      },
      paragraph: true,
    };
  });

  const meaningfulBlocks = blocks.filter((block) => {
    const value = block.node.nodeType === 'element' ? serializedText(block.node) : '';
    return value.trim().length > 0 || containsSemanticRoot(block.node);
  });
  const isEmpty = text.trim().length === 0;
  const rootChildren: SerializedNode[] = isEmpty
    ? []
    : meaningfulBlocks.map((block) => block.node);
  const root: SerializedNode = {
    nodeType: 'element',
    tag: 'div',
    namespace: HTML_NAMESPACE,
    attrs: {
      class: 'caption-content',
      'data-boundary': isEmpty ? 'empty' : 'closed-fragment',
    },
    children: rootChildren,
  };

  return {
    root,
    mathRoots,
    svgRoots,
    paragraphCount: rootChildren.filter((node) => node.nodeType === 'element' && node.tag === 'p').length,
    textLength: text.length,
  };
}

function containsSemanticRoot(node: SerializedNode): boolean {
  if (node.nodeType === 'text') return false;
  if (node.tag === 'math' || node.tag === 'svg') return true;
  return node.children.some(containsSemanticRoot);
}

function splitBlocksWithOffsets(text: string): Array<{ start: number; end: number }> {
  const ranges: Array<{ start: number; end: number }> = [];
  const pattern = /\n{2,}/g;
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > cursor) ranges.push({ start: cursor, end: match.index });
    cursor = match.index + match[0].length;
  }
  if (cursor < text.length) ranges.push({ start: cursor, end: text.length });
  if (ranges.length === 0 && text.length > 0) ranges.push({ start: 0, end: text.length });
  return ranges;
}

function renderInlineRange(blockText: string, blockStart: number, tokens: InlineToken[]): SerializedNode[] {
  const nodes: SerializedNode[] = [];
  let cursor = 0;
  const blockEnd = blockStart + blockText.length;
  const relevant = tokens
    .filter((token) => token.start >= blockStart && token.end <= blockEnd)
    .map((token) => ({ token, localStart: token.start - blockStart, localEnd: token.end - blockStart }))
    .sort((left, right) => left.localStart - right.localStart);

  for (const item of relevant) {
    if (item.localStart > cursor) appendTextWithBreaks(nodes, blockText.slice(cursor, item.localStart));
    nodes.push(item.token.node);
    cursor = Math.max(cursor, item.localEnd);
  }
  if (cursor < blockText.length) appendTextWithBreaks(nodes, blockText.slice(cursor));
  return nodes;
}

function appendTextWithBreaks(nodes: SerializedNode[], value: string): void {
  const parts = value.split('\n');
  parts.forEach((part, index) => {
    if (part.length > 0) nodes.push({ nodeType: 'text', text: part });
    if (index < parts.length - 1) {
      nodes.push({ nodeType: 'element', tag: 'br', namespace: HTML_NAMESPACE, attrs: {}, children: [] });
    }
  });
}

export function serializedText(node: SerializedNode): string {
  if (node.nodeType === 'text') return node.text;
  return (node.children ?? []).map(serializedText).join('');
}
