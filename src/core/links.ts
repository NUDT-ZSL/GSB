import type { LinkDecision, LinkKind, Representation } from './types.js';
import { unwrapEncoding } from './encoding.js';
import { parseHtmlFragment, walkNodes, type HtmlNode } from './html-parser.js';

export const URL_TOKEN_SCAN = /https?[A-Za-z0-9%:/.?=&_~#+\-!*'()]{4,}/gi;

export function findTextUrlTokens(content: string): string[] {
  const tokens: string[] = [];
  const seen = new Set<string>();
  const candidates = content.match(URL_TOKEN_SCAN) ?? [];
  for (const candidate of candidates) {
    const unwrapped = unwrapEncoding(candidate).value;
    if (!/^https?:\/\//i.test(unwrapped)) continue;
    const cleaned = candidate.replace(/[。，、；：]+$/, '');
    if (seen.has(cleaned)) continue;
    seen.add(cleaned);
    tokens.push(cleaned);
  }
  return tokens;
}

function findEmbeddedExternalUrls(value: string, siteOrigin: string): string[] {
  const found = new Set<string>();
  const origin = safeOrigin(siteOrigin);
  const originPattern = /https?:\/\/([a-z0-9.-]+)/gi;
  let match: RegExpExecArray | null;
  while ((match = originPattern.exec(value)) !== null) {
    try {
      const candidateOrigin = `https://${match[1].toLowerCase()}`;
      if (candidateOrigin !== origin && !match[1].includes('.')) continue;
      if (new URL(candidateOrigin).origin !== origin) found.add(new URL(candidateOrigin).origin);
    } catch {
      // ignore unparsable embedded fragments
    }
  }
  return [...found];
}

export function safeOrigin(base: string): string {
  try {
    return new URL(base).origin;
  } catch {
    return base.replace(/\/+$/, '');
  }
}

export function resolveLink(
  raw: string,
  repId: string,
  tag: LinkDecision['tag'],
  baseUri: string | undefined,
  siteOrigin: string,
  resourceMirror?: Record<string, string>,
): LinkDecision {
  const { value: normalized, rounds } = unwrapEncoding(raw);
  const trimmed = normalized;

  const lower = trimmed.toLowerCase();
  if (lower.startsWith('javascript:') || lower.startsWith('vbscript:') || lower.startsWith('data:text/html')) {
    return {
      repId, tag, raw, normalized: trimmed, canonical: trimmed,
      kind: 'unsafe', embeddedExternal: [], rounds,
    };
  }
  if (lower.startsWith('data:image/')) {
    return {
      repId, tag, raw, normalized: trimmed, canonical: trimmed,
      kind: 'data-image', embeddedExternal: [], rounds,
    };
  }

  const base = baseUri && /^[a-z][a-z0-9+.-]*:\/\//i.test(baseUri) ? baseUri : siteOrigin;
  let canonical: string;
  let kind: LinkKind;
  let embeddedExternal: string[] = [];
  try {
    const url = new URL(trimmed, base);
    canonical = url.href;
    if (url.protocol === 'javascript:' || url.protocol === 'vbscript:') {
      kind = 'unsafe';
    } else if (url.protocol === 'data:') {
      kind = url.pathname.startsWith('image/') ? 'data-image' : 'unsafe';
    } else if (url.protocol === 'http:' || url.protocol === 'https:') {
      kind = url.origin === safeOrigin(siteOrigin) ? 'internal' : 'external';
      embeddedExternal = findEmbeddedExternalUrls(trimmed, siteOrigin);
      if (embeddedExternal.length > 0 && kind === 'internal') {
        // An internal wrapper carrying an unwrapped off-site target is still flagged
        // through embeddedExternal; the source gate decides admission.
      }
    } else {
      kind = 'unsafe';
    }
  } catch {
    canonical = trimmed;
    kind = 'unsafe';
  }

  const decision: LinkDecision = {
    repId, tag, raw, normalized: trimmed, canonical, kind, embeddedExternal, rounds,
  };
  if (resourceMirror && resourceMirror[canonical]) {
    decision.mirrorPath = resourceMirror[canonical];
  }
  return decision;
}

export function extractLinksFromHtml(
  rep: Representation,
  siteOrigin: string,
  resourceMirror?: Record<string, string>,
): { links: LinkDecision[]; images: LinkDecision[]; maxDepth: number } {
  const parsed = parseHtmlFragment(rep.content ?? '');
  const links: LinkDecision[] = [];
  const images: LinkDecision[] = [];
  walkNodes(parsed.nodes, (node: HtmlNode) => {
    if (node.type !== 'element') return;
    if (node.tag === 'a' && node.attrs.href !== undefined) {
      links.push(resolveLink(node.attrs.href, rep.id, 'a', rep.baseUri, siteOrigin, resourceMirror));
    }
    if (node.tag === 'img' && node.attrs.src !== undefined) {
      images.push(resolveLink(node.attrs.src, rep.id, 'img', rep.baseUri, siteOrigin, resourceMirror));
    }
  });
  return { links, images, maxDepth: parsed.maxDepth };
}

export function extractLinksFromText(
  rep: Representation,
  siteOrigin: string,
  resourceMirror?: Record<string, string>,
): LinkDecision[] {
  const content = rep.content ?? '';
  const matches = findTextUrlTokens(content);
  const seen = new Set<string>();
  const links: LinkDecision[] = [];
  for (const rawUrl of matches) {
    if (seen.has(rawUrl)) continue;
    seen.add(rawUrl);
    links.push(resolveLink(rawUrl, rep.id, 'text-url', rep.baseUri, siteOrigin, resourceMirror));
  }
  return links;
}

export function linkDestinationKey(link: LinkDecision): string {
  return link.canonical;
}
