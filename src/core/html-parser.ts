import { decodeHtmlEntities } from './encoding.js';

export interface HtmlTextNode {
  type: 'text';
  value: string;
}

export interface HtmlElementNode {
  type: 'element';
  tag: string;
  attrs: Record<string, string>;
  children: HtmlNode[];
  depth: number;
}

export type HtmlNode = HtmlTextNode | HtmlElementNode;

const VOID_TAGS = new Set([
  'br', 'img', 'hr', 'input', 'meta', 'link', 'area', 'base', 'col', 'embed', 'source', 'track', 'wbr',
]);

const RAWTEXT_TAGS = new Set(['script', 'style', 'noscript', 'template']);

const BLOCK_TAGS = new Set([
  'p', 'div', 'br', 'li', 'ul', 'ol', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
  'section', 'article', 'header', 'footer', 'blockquote', 'tr', 'table', 'hr', 'pre', 'fieldset',
]);

function decodeAttr(value: string): string {
  return decodeHtmlEntities(value).replace(/\u00a0/g, ' ');
}

function parseAttributes(raw: string): Record<string, string> {
  const attrs: Record<string, string> = {};
  const pattern = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(raw)) !== null) {
    const name = match[1].toLowerCase();
    const value = match[2] ?? match[3] ?? match[4] ?? '';
    attrs[name] = decodeAttr(value);
  }
  return attrs;
}

export function parseHtmlFragment(html: string): ParsedFragment {
  const root: HtmlElementNode = { type: 'element', tag: '#root', attrs: {}, children: [], depth: 0 };
  const stack: HtmlElementNode[] = [root];
  let index = 0;
  let maxDepth = 0;

  const currentParent = (): HtmlElementNode => stack[stack.length - 1] ?? root;

  const pushText = (value: string): void => {
    if (value.length === 0) return;
    const parent = currentParent();
    const last = parent.children[parent.children.length - 1];
    if (last && last.type === 'text') {
      last.value += value;
    } else {
      parent.children.push({ type: 'text', value });
    }
  };

  while (index < html.length) {
    const nextTag = html.indexOf('<', index);
    if (nextTag === -1) {
      pushText(html.slice(index));
      break;
    }
    if (nextTag > index) pushText(html.slice(index, nextTag));

    if (html.startsWith('<!--', nextTag)) {
      const end = html.indexOf('-->', nextTag + 4);
      index = end === -1 ? html.length : end + 3;
      continue;
    }
    if (html.startsWith('<!', nextTag) || html.startsWith('<?', nextTag)) {
      const end = html.indexOf('>', nextTag);
      index = end === -1 ? html.length : end + 1;
      continue;
    }

    const tagEnd = html.indexOf('>', nextTag);
    if (tagEnd === -1) {
      pushText(html.slice(nextTag));
      break;
    }
    let tagSource = html.slice(nextTag + 1, tagEnd);
    const selfClosing = tagSource.endsWith('/');
    if (selfClosing) tagSource = tagSource.slice(0, -1);

    const trimmedSource = tagSource.trimStart();
    const closingMatch = /^\/\s*([a-zA-Z][-a-zA-Z0-9]*)/.exec(trimmedSource);
    if (closingMatch) {
      const closingName = closingMatch[1].toLowerCase();
      index = tagEnd + 1;
      for (let depth = stack.length - 1; depth >= 1; depth -= 1) {
        if (stack[depth].tag === closingName) {
          stack.length = depth;
          break;
        }
      }
      continue;
    }

    const nameMatch = /^([a-zA-Z][-a-zA-Z0-9]*)/.exec(tagSource);
    if (!nameMatch) {
      pushText(html.slice(nextTag, tagEnd + 1));
      index = tagEnd + 1;
      continue;
    }

    const tagName = nameMatch[1].toLowerCase();
    const attrSource = tagSource.slice(nameMatch[0].length);
    const attrs = parseAttributes(attrSource);
    index = tagEnd + 1;

    const element: HtmlElementNode = {
      type: 'element',
      tag: tagName,
      attrs,
      children: [],
      depth: stack.length,
    };
    maxDepth = Math.max(maxDepth, element.depth);
    currentParent().children.push(element);

    if (RAWTEXT_TAGS.has(tagName)) {
      const closePattern = new RegExp(`</${tagName}[^>]*>`, 'i');
      const rest = html.slice(index);
      const closeMatch = closePattern.exec(rest);
      if (closeMatch && closeMatch.index !== undefined) {
        index += closeMatch.index + closeMatch[0].length;
      } else {
        index = html.length;
      }
      continue;
    }

    if (!VOID_TAGS.has(tagName) && !selfClosing) {
      stack.push(element);
    }
  }

  return { nodes: root.children, maxDepth };
}

export interface ParsedFragment {
  nodes: HtmlNode[];
  maxDepth: number;
}

export function walkNodes(nodes: HtmlNode[], visit: (node: HtmlNode, parent: HtmlElementNode | null) => void, parent: HtmlElementNode | null = null): void {
  for (const node of nodes) {
    visit(node, parent);
    if (node.type === 'element') walkNodes(node.children, visit, node);
  }
}

export function htmlToText(nodes: HtmlNode[]): string {
  let output = '';
  const append = (value: string): void => {
    output += value;
  };
  const render = (list: HtmlNode[]): void => {
    for (const node of list) {
      if (node.type === 'text') {
        append(node.value);
        continue;
      }
      const isBlock = BLOCK_TAGS.has(node.tag);
      if (node.tag === 'br') append('\n');
      if (isBlock && output.length > 0 && !output.endsWith('\n')) append('\n');
      if (node.tag === 'li') append('· ');
      render(node.children);
      if (isBlock) append('\n');
    }
  };
  render(nodes);
  return output.replace(/ /g, ' ').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
}

export function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}
