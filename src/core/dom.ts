import { HTML_NAMESPACE, SVG_NAMESPACE } from './sanitize.js';
import type { Placement, PlacementResult, SanitizedNode } from './types.js';

const SVG_TAG_CASE: Record<string, string> = {
  lineargradient: 'linearGradient',
  radialgradient: 'radialGradient',
  clippath: 'clipPath',
  foreignobject: 'foreignObject',
};

export function renderNode(node: SanitizedNode): Node {
  if (node.type === 'text') {
    return document.createTextNode(node.text);
  }
  const tagName = node.namespace === SVG_NAMESPACE ? (SVG_TAG_CASE[node.tag] ?? node.tag) : node.tag;
  const element = node.namespace === HTML_NAMESPACE
    ? document.createElement(tagName)
    : document.createElementNS(node.namespace, tagName);
  for (const [name, value] of Object.entries(node.attrs)) {
    try {
      element.setAttribute(name, value);
    } catch {
      // Invalid attribute names are already filtered by the sanitizer.
    }
  }
  for (const child of node.children) {
    element.appendChild(renderNode(child));
  }
  return element;
}

export function renderPlacementElement(result: PlacementResult, placement: Placement = result.placement): HTMLElement {
  const host = document.createElement('div');
  host.className = `rendered-placement rendered-${placement}`;
  host.dataset.placement = placement;
  host.dataset.applicable = String(result.applicable);
  host.appendChild(renderNode(result.root));
  return host;
}

export function inspectDomNode(node: Node): SanitizedNode {
  if (node.nodeType === Node.TEXT_NODE) {
    return {
      type: 'text',
      text: node.textContent ?? '',
      sourceStart: 0,
      sourceEnd: 0,
    };
  }
  if (node.nodeType !== Node.ELEMENT_NODE) {
    return { type: 'text', text: '', sourceStart: 0, sourceEnd: 0 };
  }
  const element = node as Element;
  const attrs: Record<string, string> = {};
  for (const attribute of Array.from(element.attributes)) {
    attrs[attribute.name] = attribute.value;
  }
  return {
    type: 'element',
    tag: (element.localName || element.tagName).toLowerCase(),
    namespace: element.namespaceURI ?? HTML_NAMESPACE,
    attrs,
    children: Array.from(element.childNodes).map(inspectDomNode),
    sourceStart: 0,
    sourceEnd: 0,
  };
}

export interface SecurityEvidence {
  scriptElements: number;
  eventAttributes: number;
  externalUrls: string[];
  dangerousUrls: string[];
  externalElements: Array<{ tag: string; attribute: string; value: string; namespace: string }>;
}

export function collectSecurityEvidence(root: ParentNode, pageOrigin: string): SecurityEvidence {
  const externalUrls = new Set<string>();
  const dangerousUrls = new Set<string>();
  const externalElements: SecurityEvidence['externalElements'] = [];
  let scriptElements = 0;
  let eventAttributes = 0;

  root.querySelectorAll('script').forEach(() => {
    scriptElements += 1;
  });
  root.querySelectorAll('*').forEach((element) => {
    for (const attribute of Array.from(element.attributes)) {
      if (/^on[a-z]/i.test(attribute.name)) eventAttributes += 1;
      if (!['href', 'src', 'xlink:href', 'poster', 'action', 'formaction', 'background'].includes(attribute.name.toLowerCase())) {
        continue;
      }
      const value = attribute.value.trim();
      if (/^(?:javascript|vbscript|data:text\/html|file):/i.test(value.replace(/[\u0000-\u0020\u200b-\u200f\u2060\ufeff]/g, ''))) {
        dangerousUrls.add(value);
        continue;
      }
      try {
        const url = new URL(value, pageOrigin);
        if ((url.protocol === 'http:' || url.protocol === 'https:') && url.origin !== pageOrigin) {
          externalUrls.add(url.href);
          externalElements.push({
            tag: element.localName,
            attribute: attribute.name,
            value,
            namespace: element.namespaceURI ?? '',
          });
        }
      } catch {
        // Relative station paths are safe in the rendered tree.
      }
    }
  });

  return {
    scriptElements,
    eventAttributes,
    externalUrls: [...externalUrls],
    dangerousUrls: [...dangerousUrls],
    externalElements,
  };
}

export function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function serializeNodeHtml(node: SanitizedNode): string {
  if (node.type === 'text') return escapeHtml(node.text);
  const attrs = Object.entries(node.attrs)
    .map(([name, value]) => ` ${name}="${escapeHtml(value)}"`)
    .join('');
  if (['br', 'img'].includes(node.tag)) return `<${node.tag}${attrs}>`;
  return `<${node.tag}${attrs}>${node.children.map(serializeNodeHtml).join('')}</${node.tag}>`;
}

export function normalizeStructure(node: SanitizedNode): unknown {
  if (node.type === 'text') return { text: node.text };
  return {
    tag: node.tag,
    namespace: node.namespace,
    attrs: node.attrs,
    children: node.children.map(normalizeStructure),
  };
}
