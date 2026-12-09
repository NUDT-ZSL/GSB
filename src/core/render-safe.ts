import type { LinkDecision } from './types.js';
import { normalizeLineEndings } from './encoding.js';
import { parseHtmlFragment, escapeHtml, type HtmlElementNode, type HtmlNode } from './html-parser.js';
import { resolveLink, URL_TOKEN_SCAN } from './links.js';

const ALLOWED_TAGS = new Set([
  'p', 'div', 'br', 'span', 'b', 'strong', 'i', 'em', 'u', 's',
  'ul', 'ol', 'li', 'a', 'img', 'h1', 'h2', 'h3', 'h4', 'blockquote', 'hr',
]);

const ALLOWED_ATTRS: Record<string, Set<string>> = {
  a: new Set(['href', 'target', 'rel']),
  img: new Set(['src', 'alt', 'title']),
};

export interface RenderOptions {
  siteOrigin: string;
  baseUri?: string;
  resourceMirror?: Record<string, string>;
  resolveAssetUrl?: (mirrorPath: string) => string;
  resolveAnchorHref?: (decision: LinkDecision) => string;
  lazyImages?: boolean;
}

function safeUrlForAttribute(raw: string, repId: string, tag: 'a' | 'img', options: RenderOptions): LinkDecision {
  return resolveLink(raw, repId, tag, options.baseUri, options.siteOrigin, options.resourceMirror);
}

function renderNode(node: HtmlNode, repId: string, options: RenderOptions): string {
  if (node.type === 'text') return escapeHtml(node.value);
  const element = node as HtmlElementNode;
  const tag = element.tag;
  if (tag === '#root') return element.children.map((child) => renderNode(child, repId, options)).join('');
  if (!ALLOWED_TAGS.has(tag)) {
    return element.children.map((child) => renderNode(child, repId, options)).join('');
  }

  const allowedAttrs = ALLOWED_ATTRS[tag] ?? new Set<string>();
  const attrParts: string[] = [];

  for (const [name, value] of Object.entries(element.attrs)) {
    if (name.startsWith('on') || name === 'style' || name === 'class' || name === 'id') continue;
    if (!allowedAttrs.has(name)) continue;
    if (name === 'href' || name === 'src') {
      const decision = safeUrlForAttribute(value, repId, tag === 'a' ? 'a' : 'img', options);
      if (decision.kind === 'unsafe') continue;
      let emitted: string;
      if (tag === 'img' && decision.mirrorPath && options.resolveAssetUrl) {
        emitted = options.resolveAssetUrl(decision.mirrorPath);
      } else if (tag === 'a' && options.resolveAnchorHref) {
        emitted = options.resolveAnchorHref(decision);
      } else {
        emitted = decision.canonical;
      }
      attrParts.push(`${name}="${escapeHtml(emitted)}"`);
        if (tag === 'img' && options.lazyImages) attrParts.push('loading="lazy"', 'decoding="async"');
      if (tag === 'a' && decision.kind === 'external') {
        attrParts.push('target="_blank"', 'rel="noopener noreferrer"');
      }
      continue;
    }
    attrParts.push(`${name}="${escapeHtml(value)}"`);
  }

  if (tag === 'a' && !attrParts.some((part) => part.startsWith('href='))) {
    return element.children.map((child) => renderNode(child, repId, options)).join('');
  }

  const attrs = attrParts.length > 0 ? ` ${attrParts.join(' ')}` : '';
  if (tag === 'br' || tag === 'hr' || tag === 'img') {
    return `<${tag}${attrs}>`;
  }
  const inner = element.children.map((child) => renderNode(child, repId, options)).join('');
  return `<${tag}${attrs}>${inner}</${tag}>`;
}

export function renderSafeHtml(rawHtml: string, repId: string, options: RenderOptions): string {
  const parsed = parseHtmlFragment(rawHtml);
  return parsed.nodes.map((node) => renderNode(node, repId, options)).join('');
}

function linkifyLine(line: string, options: RenderOptions, repId: string): string {
  const pattern = new RegExp(URL_TOKEN_SCAN.source, 'gi');
  let output = '';
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(line)) !== null) {
    const rawToken = match[0];
    let trailing = '';
    const token = rawToken.replace(/[.,;:'")!*]+$/, (tail) => {
      trailing = tail;
      return '';
    });
    const decision = resolveLink(token, repId, 'text-url', undefined, options.siteOrigin, options.resourceMirror);
    const valid = decision.kind !== 'unsafe' && /^https?:\/\//i.test(decision.canonical);
    output += escapeHtml(line.slice(cursor, match.index));
    if (valid) {
      const href = options.resolveAnchorHref ? options.resolveAnchorHref(decision) : decision.canonical;
      const external = decision.kind === 'external' ? ' target="_blank" rel="noopener noreferrer"' : '';
      output += `<a href="${escapeHtml(href)}"${external}>${escapeHtml(token)}</a>`;
      output += escapeHtml(trailing);
    } else {
      output += escapeHtml(rawToken);
    }
    cursor = match.index + rawToken.length;
    if (pattern.lastIndex === match.index) pattern.lastIndex += 1;
  }
  output += escapeHtml(line.slice(cursor));
  return output;
}

export function renderPlainAsHtml(text: string, options: RenderOptions, repId: string): string {
  return normalizeLineEndings(text)
    .split('\n')
    .map((line) => `<p>${linkifyLine(line, options, repId) || '<br>'}</p>`)
    .join('');
}
