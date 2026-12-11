import { decodeEntitiesOnce } from './entities.js';

export interface RawAttribute {
  name: string;
  value: string;
  index: number;
  raw: string;
}

export interface RawText {
  type: 'text';
  text: string;
  index: number;
}

export interface RawElement {
  type: 'element';
  tag: string;
  attrs: RawAttribute[];
  children: RawNode[];
  index: number;
  selfClosing: boolean;
  malformed: boolean;
}

export type RawNode = RawText | RawElement;

export interface TokenizeResult {
  nodes: RawNode[];
  truncated: boolean;
  comments: number;
  declarations: number;
}

const VOID_TAGS = new Set([
  'area',
  'base',
  'br',
  'col',
  'embed',
  'hr',
  'img',
  'input',
  'link',
  'meta',
  'param',
  'source',
  'track',
  'wbr',
]);

function isNameStart(char: string): boolean {
  return /[A-Za-z]/.test(char);
}

function parseAttributes(text: string, offset: number): RawAttribute[] {
  const attrs: RawAttribute[] = [];
  let cursor = 0;
  while (cursor < text.length) {
    while (cursor < text.length && /\s/.test(text[cursor])) cursor += 1;
    if (cursor >= text.length) break;
    if (text[cursor] === '/') {
      cursor += 1;
      continue;
    }
    const nameStart = cursor;
    while (cursor < text.length && !/[\s=/>]/.test(text[cursor])) cursor += 1;
    if (cursor === nameStart) {
      cursor += 1;
      continue;
    }
    const rawName = text.slice(nameStart, cursor);
    const name = rawName.toLowerCase();
    while (cursor < text.length && /\s/.test(text[cursor])) cursor += 1;
    let value = '';
    if (text[cursor] === '=') {
      cursor += 1;
      while (cursor < text.length && /\s/.test(text[cursor])) cursor += 1;
      const quote = text[cursor];
      if (quote === '"' || quote === "'") {
        cursor += 1;
        const valueStart = cursor;
        while (cursor < text.length && text[cursor] !== quote) cursor += 1;
        value = text.slice(valueStart, cursor);
        if (text[cursor] === quote) cursor += 1;
      } else {
        const valueStart = cursor;
        while (cursor < text.length && !/[\s>]/.test(text[cursor])) cursor += 1;
        value = text.slice(valueStart, cursor);
      }
    }
    attrs.push({
      name,
      value: decodeEntitiesOnce(value),
      index: offset + nameStart,
      raw: text.slice(nameStart, cursor),
    });
  }
  return attrs;
}

function findTagEnd(source: string, start: number): number {
  let quote = '';
  for (let cursor = start; cursor < source.length; cursor += 1) {
    const char = source[cursor];
    if (quote) {
      if (char === quote) quote = '';
      continue;
    }
    if (char === '"' || char === "'") {
      quote = char;
      continue;
    }
    if (char === '>') return cursor;
  }
  return -1;
}

/**
 * 片段方言只使用 HTML 的一个受限子集。解析器保留原始位置，允许未知标签
 * 与截断输入，以便裁定器先做安全扫描，再由白名单重建实际 DOM。
 */
export function tokenize(source: string): TokenizeResult {
  const root: RawElement = {
    type: 'element',
    tag: '#root',
    attrs: [],
    children: [],
    index: 0,
    selfClosing: false,
    malformed: false,
  };
  const stack: RawElement[] = [root];
  let textBuffer = '';
  let textIndex = 0;
  let truncated = false;
  let comments = 0;
  let declarations = 0;
  let cursor = 0;

  const flushText = (): void => {
    if (!textBuffer) return;
    stack[stack.length - 1].children.push({
      type: 'text',
      text: decodeEntitiesOnce(textBuffer),
      index: textIndex,
    });
    textBuffer = '';
  };

  while (cursor < source.length) {
    const char = source[cursor];
    if (char !== '<') {
      if (!textBuffer) textIndex = cursor;
      textBuffer += char;
      cursor += 1;
      continue;
    }

    if (source.startsWith('<!--', cursor)) {
      flushText();
      const end = source.indexOf('-->', cursor + 4);
      comments += 1;
      if (end === -1) {
        truncated = true;
        break;
      }
      cursor = end + 3;
      continue;
    }

    if (source[cursor + 1] === '!' || source[cursor + 1] === '?') {
      flushText();
      const end = findTagEnd(source, cursor + 2);
      declarations += 1;
      if (end === -1) {
        truncated = true;
        break;
      }
      cursor = end + 1;
      continue;
    }

    if (source[cursor + 1] === '/') {
      const end = findTagEnd(source, cursor + 2);
      if (end === -1) {
        if (!textBuffer) textIndex = cursor;
        textBuffer += source.slice(cursor);
        truncated = true;
        break;
      }
      flushText();
      const closeName = source
        .slice(cursor + 2, end)
        .trim()
        .toLowerCase()
        .replace(/\/$/, '');
      for (let depth = stack.length - 1; depth >= 1; depth -= 1) {
        if (stack[depth].tag === closeName) {
          stack.length = depth;
          break;
        }
      }
      cursor = end + 1;
      continue;
    }

    if (!isNameStart(source[cursor + 1] ?? '')) {
      if (!textBuffer) textIndex = cursor;
      textBuffer += char;
      cursor += 1;
      continue;
    }

    flushText();
    const tagStart = cursor;
    let nameEnd = cursor + 1;
    while (nameEnd < source.length && /[A-Za-z0-9:_-]/.test(source[nameEnd])) nameEnd += 1;
    const tag = source.slice(cursor + 1, nameEnd).toLowerCase();
    const end = findTagEnd(source, nameEnd);
    if (end === -1) {
      stack[stack.length - 1].children.push({
        type: 'text',
        text: source.slice(tagStart),
        index: tagStart,
      });
      truncated = true;
      break;
    }
    const inside = source.slice(nameEnd, end);
    const selfClosing = /\/\s*$/.test(inside);
    const attrText = selfClosing ? inside.replace(/\/\s*$/, '') : inside;
    const element: RawElement = {
      type: 'element',
      tag,
      attrs: parseAttributes(attrText, nameEnd),
      children: [],
      index: tagStart,
      selfClosing,
      malformed: false,
    };
    stack[stack.length - 1].children.push(element);
    if (!selfClosing && !VOID_TAGS.has(tag)) stack.push(element);
    cursor = end + 1;
  }

  flushText();
  return { nodes: root.children, truncated, comments, declarations };
}

export function walkElements(nodes: RawNode[], visitor: (node: RawElement, ancestors: RawElement[]) => void): void {
  const visit = (list: RawNode[], ancestors: RawElement[]): void => {
    for (const node of list) {
      if (node.type !== 'element') continue;
      visitor(node, ancestors);
      visit(node.children, [...ancestors, node]);
    }
  };
  visit(nodes, []);
}

export function attribute(node: RawElement, name: string): RawAttribute | undefined {
  const lower = name.toLowerCase();
  for (let index = node.attrs.length - 1; index >= 0; index -= 1) {
    if (node.attrs[index].name === lower) return node.attrs[index];
  }
  return undefined;
}
