import type { LinkRole, RenderNode } from './types.js';

function readChildren(element: Element): RenderNode[] {
  const nodes: RenderNode[] = [];
  for (const child of Array.from(element.childNodes)) {
    const node = readDomNode(child);
    if (node) nodes.push(node);
  }
  return nodes;
}

export function readDomNode(node: Node): RenderNode | null {
  if (node.nodeType === Node.TEXT_NODE) {
    return { kind: 'text', value: node.nodeValue ?? '' };
  }
  if (node.nodeType !== Node.ELEMENT_NODE) return null;

  const element = node as Element;
  const tag = element.tagName;

  if (tag === 'STRONG') return { kind: 'strong', children: readChildren(element) };
  if (tag === 'SUB') return { kind: 'sub', children: readChildren(element) };
  if (tag === 'SUP') return { kind: 'sup', children: readChildren(element) };
  if (tag === 'IMG') {
    return {
      kind: 'image',
      src: element.getAttribute('src') ?? '',
      alt: element.getAttribute('alt') ?? '',
    };
  }
  if (tag === 'A') {
    return {
      kind: 'link',
      role: ((element as HTMLElement).dataset.linkRole as LinkRole | undefined) ?? 'label',
      href: element.getAttribute('href') ?? '',
      children: readChildren(element),
    };
  }

  if (element.classList.contains('fraction')) {
    const numerator = Array.from(element.children).find((child) => child.classList.contains('fraction-numerator'));
    const denominator = Array.from(element.children).find((child) => child.classList.contains('fraction-denominator'));
    return {
      kind: 'fraction',
      numerator: numerator ? readChildren(numerator) : [],
      denominator: denominator ? readChildren(denominator) : [],
    };
  }

  if (element.classList.contains('radical')) {
    const body = Array.from(element.children).find((child) => child.classList.contains('radical-body'));
    return { kind: 'radical', children: body ? readChildren(body) : readChildren(element) };
  }

  if (element.classList.contains('math')) {
    return { kind: 'math', children: readChildren(element) };
  }

  if (tag === 'SPAN') {
    return { kind: 'math', children: readChildren(element) };
  }

  return { kind: 'text', value: element.textContent ?? '' };
}

export function readBlockTree(blockElement: Element): RenderNode[] {
  return readChildren(blockElement);
}

export interface DomProbe {
  scriptElements: Array<{ src: string; inlineLength: number; insideEntry: boolean }>;
  entryScriptMutations: number;
  eventAttributes: string[];
  suspiciousAttributes: string[];
  entryCount: number;
  acceptedCount: number;
  rejectedCount: number;
  externalResourceEntries: Array<{ name: string; initiatorType: string }>;
}

const SUSPICIOUS_ATTR = /^(on[a-z0-9]+|data[-_. :]|x[-_. :]|[A-Za-z0-9_$]*[\u200b-\u200f\ufeff][A-Za-z0-9_$.-]*)$/i;

export function probeDocument(cardList: HTMLElement, entryScriptMutations: number): DomProbe {
  const scriptElements = Array.from(document.scripts).map((script) => ({
    src: script.src,
    inlineLength: script.textContent?.length ?? 0,
    insideEntry: Boolean(script.closest('[data-entry-id]')),
  }));

  const eventAttributes: string[] = [];
  const suspiciousAttributes: string[] = [];
  const cards = Array.from(cardList.querySelectorAll<HTMLElement>('[data-entry-id]'));
  for (const card of cards) {
    for (const element of Array.from(card.querySelectorAll<Element>('*'))) {
      for (const attribute of Array.from(element.attributes)) {
        if (/^on/i.test(attribute.name)) eventAttributes.push(`${card.dataset.entryId}:${attribute.name}`);
        if (SUSPICIOUS_ATTR.test(attribute.name) && !['data-entry-id', 'data-verdict', 'data-bank-id', 'data-block-id', 'data-block-role', 'data-link-role', 'data-issue-code'].includes(attribute.name)) {
          suspiciousAttributes.push(`${card.dataset.entryId}:${attribute.name}`);
        }
      }
    }
  }

  const externalResourceEntries = performance
    .getEntriesByType('resource')
    .filter((entry) => {
      try {
        const url = new URL(entry.name, location.href);
        return url.origin !== location.origin && (url.protocol === 'http:' || url.protocol === 'https:');
      } catch {
        return false;
      }
    })
    .map((entry) => ({ name: entry.name, initiatorType: (entry as PerformanceResourceTiming).initiatorType }));

  return {
    scriptElements,
    entryScriptMutations,
    eventAttributes: Array.from(new Set(eventAttributes)),
    suspiciousAttributes: Array.from(new Set(suspiciousAttributes)),
    entryCount: cards.length,
    acceptedCount: cardList.querySelectorAll('[data-verdict="accepted"]').length,
    rejectedCount: cardList.querySelectorAll('[data-verdict="rejected"]').length,
    externalResourceEntries,
  };
}
