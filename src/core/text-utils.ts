import type { ElementNode, ParseNode, SourceRange } from './types.js';

const NAMED_ENTITIES: Record<string, string> = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  nbsp: '\u00A0',
  copy: '©',
  reg: '®',
  trade: '™',
  hellip: '…',
  mdash: '—',
  ndash: '–',
  times: '×',
  divide: '÷',
  ge: '≥',
  le: '≤',
  deg: '°',
  radic: '√',
};

export function decodeEntities(value: string): string {
  return value.replace(/&(#x[0-9a-fA-F]+|#\d+|[a-zA-Z][a-zA-Z0-9]+);/g, (match, entity: string) => {
    if (entity.startsWith('#x') || entity.startsWith('#X')) {
      const codePoint = Number.parseInt(entity.slice(2), 16);
      return Number.isFinite(codePoint) ? String.fromCodePoint(codePoint) : match;
    }
    if (entity.startsWith('#')) {
      const codePoint = Number.parseInt(entity.slice(1), 10);
      return Number.isFinite(codePoint) ? String.fromCodePoint(codePoint) : match;
    }
    return NAMED_ENTITIES[entity] ?? match;
  });
}

export function escapeHtml(value: string): string {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

export function byteLength(value: string): number {
  return Buffer.byteLength(value, 'utf8');
}

export function rangeFromCharIndices(html: string, charStart: number, charEnd: number): SourceRange {
  const safeStart = Math.max(0, Math.min(charStart, html.length));
  const safeEnd = Math.max(safeStart, Math.min(charEnd, html.length));
  return {
    charStart: safeStart,
    charEnd: safeEnd,
    byteStart: Buffer.byteLength(html.slice(0, safeStart), 'utf8'),
    byteEnd: Buffer.byteLength(html.slice(0, safeEnd), 'utf8'),
  };
}

export function excerptForRange(html: string, range: SourceRange, maxChars = 160): string {
  const start = range.charStart ?? 0;
  const end = range.charEnd ?? start + 80;
  const raw = html.slice(start, end).replace(/\s+/g, ' ').trim();
  return raw.length > maxChars ? `${raw.slice(0, maxChars)}…` : raw;
}

export function isBlankText(value: string): boolean {
  return value.trim().length === 0;
}

export function sameText(a: string, b: string): boolean {
  return a === b;
}

export function elementChildren(node: ElementNode): ElementNode[] {
  return node.children.filter((child): child is ElementNode => child.type === 'element');
}

export function pathPart(node: ElementNode): string {
  const parent = node.parent;
  if (!parent) return node.tag.toLowerCase();
  if (['table', 'thead', 'tbody', 'tfoot', 'colgroup', 'caption'].includes(node.tag.toLowerCase())) {
    return node.tag.toLowerCase();
  }
  const sameTag = elementChildren(parent).filter((child) => child.tag === node.tag);
  const index = sameTag.indexOf(node);
  return `${node.tag.toLowerCase()}:nth-of-type(${index + 1})`;
}

export function domPath(node: ElementNode, stop?: ElementNode): string {
  const parts: string[] = [];
  let current: ElementNode | undefined = node;
  while (current) {
    parts.unshift(current === stop ? current.tag.toLowerCase() : pathPart(current));
    if (stop && current === stop) break;
    current = current.parent;
  }
  return parts.join('>');
}

export function findElements(node: ParseNode, predicate: (element: ElementNode) => boolean, output: ElementNode[] = []): ElementNode[] {
  if (node.type === 'element') {
    if (predicate(node)) output.push(node);
    for (const child of node.children) findElements(child, predicate, output);
  }
  return output;
}

export function findByTag(node: ParseNode, tag: string): ElementNode[] {
  const wanted = tag.toLowerCase();
  return findElements(node, (element) => element.tag.toLowerCase() === wanted);
}

export function getAttr(node: ElementNode, name: string): string | undefined {
  return node.attrs.get(name.toLowerCase());
}

export function setParentLinks(root: ElementNode): void {
  const walk = (node: ElementNode) => {
    for (const child of node.children) {
      if (child.type === 'element') {
        child.parent = node;
        walk(child);
      }
    }
  };
  walk(root);
}

export function stableHash(value: string): string {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16).padStart(8, '0');
}
