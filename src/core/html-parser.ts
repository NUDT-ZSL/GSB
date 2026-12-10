import type {
  CommentNode,
  ElementNode,
  ParseNode,
  ParseResult,
  ReviewIssue,
  SourceRange,
  TextNode,
} from './types.js';
import { decodeEntities, rangeFromCharIndices, setParentLinks } from './text-utils.js';

interface TagToken {
  kind: 'tag';
  tag: string;
  closing: boolean;
  selfClosing: boolean;
  start: number;
  end: number;
  attrs: Map<string, string>;
  attrRanges: Map<string, SourceRange>;
  malformed: boolean;
}

interface TextToken {
  kind: 'text';
  value: string;
  start: number;
  end: number;
}

interface CommentToken {
  kind: 'comment';
  value: string;
  start: number;
  end: number;
  unterminated: boolean;
}

type Token = TagToken | TextToken | CommentToken;

const VOID_TAGS = new Set([
  'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
  'meta', 'param', 'source', 'track', 'wbr',
]);

const TABLE_SECTION_TAGS = new Set(['thead', 'tbody', 'tfoot']);

function issue(
  code: ReviewIssue['code'],
  category: ReviewIssue['category'],
  message: string,
  path: string,
  start: number,
  end: number,
  html: string,
  severity: ReviewIssue['severity'] = 'block',
): ReviewIssue {
  const range = rangeFromCharIndices(html, start, end);
  const excerpt = html.slice(start, Math.min(end, start + 180)).replace(/\s+/g, ' ').trim();
  return { code, category, message, path, range, excerpt: excerpt.slice(0, 180), severity };
}

function tokenize(html: string): { tokens: Token[]; issues: ReviewIssue[] } {
  const tokens: Token[] = [];
  const issues: ReviewIssue[] = [];
  let index = 0;

  while (index < html.length) {
    const nextLt = html.indexOf('<', index);
    if (nextLt === -1) {
      const value = decodeEntities(html.slice(index));
      if (value.length > 0) tokens.push({ kind: 'text', value, start: index, end: html.length });
      break;
    }
    if (nextLt > index) {
      const value = decodeEntities(html.slice(index, nextLt));
      if (value.length > 0) tokens.push({ kind: 'text', value, start: index, end: nextLt });
    }

    if (html.startsWith('<!--', nextLt)) {
      const close = html.indexOf('-->', nextLt + 4);
      if (close === -1) {
        tokens.push({
          kind: 'comment',
          value: html.slice(nextLt + 4),
          start: nextLt,
          end: html.length,
          unterminated: true,
        });
        issues.push(issue('UNTERMINATED_COMMENT', 'malformed-markup', 'HTML 注释缺少结束标记 -->', 'html/comment', nextLt, html.length, html));
        index = html.length;
      } else {
        tokens.push({
          kind: 'comment',
          value: html.slice(nextLt + 4, close),
          start: nextLt,
          end: close + 3,
          unterminated: false,
        });
        index = close + 3;
      }
      continue;
    }

    if (html.startsWith('<!', nextLt) || html.startsWith('<?', nextLt)) {
      const close = html.indexOf('>', nextLt);
      const end = close === -1 ? html.length : close + 1;
      if (close === -1) issues.push(issue('UNTERMINATED_MARKUP', 'malformed-markup', '声明或处理指令缺少结束符 >', 'html/markup', nextLt, html.length, html));
      index = end;
      continue;
    }

    const tagStart = nextLt;
    let cursor = tagStart + 1;
    let closing = false;
    if (html[cursor] === '/') {
      closing = true;
      cursor += 1;
    }
    const nameMatch = /^[A-Za-z][A-Za-z0-9-]*/.exec(html.slice(cursor));
    if (!nameMatch) {
      issues.push(issue('INVALID_TAG_START', 'malformed-markup', '无法识别的标签起始边界', 'html/tag', tagStart, Math.min(tagStart + 24, html.length), html));
      index = tagStart + 1;
      continue;
    }
    const tag = nameMatch[0].toLowerCase();
    cursor += nameMatch[0].length;
    const attrs = new Map<string, string>();
    const attrRanges = new Map<string, SourceRange>();
    let malformed = false;
    let selfClosing = false;

    if (!closing) {
      while (cursor < html.length) {
        while (cursor < html.length && /\s/.test(html[cursor])) cursor += 1;
        if (cursor >= html.length) break;
        if (html[cursor] === '>') break;
        if (html[cursor] === '/') {
          selfClosing = true;
          cursor += 1;
          while (cursor < html.length && /\s/.test(html[cursor])) cursor += 1;
          if (html[cursor] === '>') break;
          continue;
        }

        const attrStart = cursor;
        const attrNameMatch = /^[^\s=/>"]+/.exec(html.slice(cursor));
        if (!attrNameMatch) {
          malformed = true;
          issues.push(issue('MALFORMED_ATTRIBUTE', 'attribute-boundary', '属性名边界无法解析', `html/${tag}/attribute`, attrStart, Math.min(attrStart + 40, html.length), html));
          cursor += 1;
          continue;
        }
        const attrName = attrNameMatch[0].toLowerCase();
        cursor += attrNameMatch[0].length;
        let value = '';
        let valueEnd = cursor;
        while (cursor < html.length && /\s/.test(html[cursor])) cursor += 1;
        if (html[cursor] === '=') {
          cursor += 1;
          while (cursor < html.length && /\s/.test(html[cursor])) cursor += 1;
          if (html[cursor] === '"' || html[cursor] === "'") {
            const quote = html[cursor];
            const valueStart = cursor + 1;
            cursor += 1;
            const closingQuote = html.indexOf(quote, cursor);
            if (closingQuote === -1) {
              malformed = true;
              value = html.slice(valueStart);
              valueEnd = html.length;
              issues.push(issue(
                'UNTERMINATED_ATTRIBUTE_VALUE',
                'attribute-boundary',
                `属性 ${attrName} 的引号边界未闭合，解析器可能把后续标签吞入属性`,
                `html/${tag}/@${attrName}`,
                attrStart,
                html.length,
                html,
              ));
              cursor = html.length;
            } else {
              value = html.slice(valueStart, closingQuote);
              valueEnd = closingQuote + 1;
              cursor = closingQuote + 1;
            }
          } else {
            const valueStart = cursor;
            while (cursor < html.length && !/\s/.test(html[cursor]) && html[cursor] !== '>') cursor += 1;
            value = html.slice(valueStart, cursor);
            valueEnd = cursor;
          }
        }
        attrs.set(attrName, decodeEntities(value));
        attrRanges.set(attrName, rangeFromCharIndices(html, attrStart, valueEnd));
      }
    } else {
      while (cursor < html.length && html[cursor] !== '>') cursor += 1;
    }

    let end = cursor;
    if (html[cursor] === '>') {
      end = cursor + 1;
      cursor += 1;
    } else {
      malformed = true;
      issues.push(issue('UNTERMINATED_TAG', 'malformed-markup', `标签 ${tag} 缺少结束尖括号`, `html/${tag}`, tagStart, html.length, html));
    }

    tokens.push({
      kind: 'tag',
      tag,
      closing,
      selfClosing: selfClosing || VOID_TAGS.has(tag),
      start: tagStart,
      end,
      attrs,
      attrRanges,
      malformed,
    });
    index = cursor;
  }

  return { tokens, issues };
}

function makeElement(token: TagToken): ElementNode {
  return {
    type: 'element',
    tag: token.tag,
    attrs: token.attrs,
    attrRanges: token.attrRanges,
    range: rangeFromCharIndices('', 0, 0) as SourceRange,
    children: [],
    selfClosing: token.selfClosing,
  };
}

function cloneRangeFromToken(html: string, token: TagToken): SourceRange {
  return rangeFromCharIndices(html, token.start, token.end);
}

function implicitElement(tag: string, html: string, at: number): ElementNode {
  return {
    type: 'element',
    tag,
    attrs: new Map(),
    attrRanges: new Map(),
    range: rangeFromCharIndices(html, at, at),
    children: [],
    implicit: true,
  };
}

function isElement(node: ParseNode | undefined): node is ElementNode {
  return node?.type === 'element';
}

export function parseHtmlFragment(html: string): ParseResult {
  const { tokens, issues: tokenizerIssues } = tokenize(html);
  const root: ElementNode = {
    type: 'element',
    tag: '#document',
    attrs: new Map(),
    attrRanges: new Map(),
    range: rangeFromCharIndices(html, 0, html.length),
    children: [],
  };
  const stack: ElementNode[] = [root];
  const comments: CommentNode[] = [];
  const parseIssues: ReviewIssue[] = [];

  const current = (): ElementNode => stack[stack.length - 1];
  const append = (node: ParseNode): void => {
    current().children.push(node);
    if (node.type === 'comment') comments.push(node);
  };

  const closeTo = (tag: string, token: TagToken): void => {
    for (let depth = stack.length - 1; depth >= 1; depth -= 1) {
      if (stack[depth].tag === tag) {
        while (stack.length > depth) stack.pop();
        return;
      }
    }
    parseIssues.push(issue(
      'MISMATCHED_CLOSING_TAG',
      'malformed-markup',
      `闭合标签 </${tag}> 没有匹配的开标签，浏览器重排可能改变单元归属`,
      `html/${tag}`,
      token.start,
      token.end,
      html,
    ));
  };

  for (const token of tokens) {
    if (token.kind === 'text') {
      const node: TextNode = { type: 'text', value: token.value, range: rangeFromCharIndices(html, token.start, token.end) };
      append(node);
      continue;
    }
    if (token.kind === 'comment') {
      const node: CommentNode = {
        type: 'comment',
        value: token.value,
        range: rangeFromCharIndices(html, token.start, token.end),
      };
      append(node);
      continue;
    }

    if (token.closing) {
      if (VOID_TAGS.has(token.tag)) continue;
      closeTo(token.tag, token);
      continue;
    }

    const element = makeElement(token);
    element.range = cloneRangeFromToken(html, token);
    const parent = current();

    if (TABLE_SECTION_TAGS.has(token.tag)) {
      while (stack.length > 1 && TABLE_SECTION_TAGS.has(current().tag)) stack.pop();
    }

    if (token.tag === 'tr') {
      while (stack.length > 1 && (current().tag === 'td' || current().tag === 'th' || current().tag === 'tr')) stack.pop();
      if (current().tag === 'table') {
        const tbody = implicitElement('tbody', html, token.start);
        current().children.push(tbody);
        stack.push(tbody);
      }
    }

    if (token.tag === 'td' || token.tag === 'th') {
      while (stack.length > 1 && (current().tag === 'td' || current().tag === 'th')) stack.pop();
      if (current().tag === 'tr') {
        // normal cell
      } else if (TABLE_SECTION_TAGS.has(current().tag)) {
        const row = implicitElement('tr', html, token.start);
        current().children.push(row);
        stack.push(row);
      } else if (current().tag === 'table') {
        const tbody = implicitElement('tbody', html, token.start);
        current().children.push(tbody);
        stack.push(tbody);
        const row = implicitElement('tr', html, token.start);
        tbody.children.push(row);
        stack.push(row);
      } else if (current().tag === '#document') {
        const table = implicitElement('table', html, token.start);
        const tbody = implicitElement('tbody', html, token.start);
        const row = implicitElement('tr', html, token.start);
        row.children.push(element);
        tbody.children.push(row);
        table.children.push(tbody);
        root.children.push(table);
        stack.push(table, tbody, row);
        if (!token.selfClosing && !VOID_TAGS.has(token.tag)) stack.push(element);
        continue;
      }
    }

    parent.children.push(element);
    if (!token.selfClosing && !VOID_TAGS.has(token.tag)) stack.push(element);
  }

  for (const element of stack.slice(1)) {
    if (element.implicit) continue;
    parseIssues.push(issue(
      'UNCLOSED_TAG',
      'malformed-markup',
      `标签 <${element.tag}> 未闭合，容错解析会按浏览器规则补全并可能移动后续内容`,
      `html/${element.tag}`,
      element.range.charStart ?? 0,
      element.range.charEnd ?? element.range.charStart ?? 0 + 20,
      html,
      'warn',
    ));
  }

  setParentLinks(root);
  const tables: ElementNode[] = [];
  const collectTables = (node: ParseNode): void => {
    if (node.type === 'element') {
      if (node.tag === 'table') tables.push(node);
      for (const child of node.children) collectTables(child);
    }
  };
  collectTables(root);

  return {
    root,
    nodes: root.children,
    comments,
    tables,
    tokenizerIssues: tokenizerIssues,
    parseIssues,
  };
}

export function nodeText(node: ParseNode): string {
  if (node.type === 'text') return node.value;
  if (node.type === 'comment') return '';
  return node.children.map(nodeText).join('');
}

export function isElementNode(node: ParseNode): node is ElementNode {
  return isElement(node);
}
