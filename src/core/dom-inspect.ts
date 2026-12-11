import { HTML_NAMESPACE } from './markup.js';
import type { SerializedNode } from './types.js';

export function inspectNode(node: Node): SerializedNode {
  if (node.nodeType === Node.TEXT_NODE) {
    return { nodeType: 'text', text: node.textContent ?? '' };
  }
  if (node.nodeType !== Node.ELEMENT_NODE) {
    return { nodeType: 'text', text: '' };
  }

  const element = node as Element;
  const attrs: Record<string, string> = {};
  for (const attribute of Array.from(element.attributes)) {
    attrs[attribute.name] = attribute.value;
  }
  return {
    nodeType: 'element',
    tag: element.localName || element.tagName.toLowerCase(),
    namespace: element.namespaceURI ?? HTML_NAMESPACE,
    attrs,
    children: Array.from(node.childNodes).map(inspectNode),
  };
}

export function inspectElement(element: Element): SerializedNode {
  return inspectNode(element);
}

export function findFragmentContent(root: ParentNode, fragmentId: string): Element | null {
  const card = root.querySelector<HTMLElement>(`[data-fragment-id="${cssEscape(fragmentId)}"]`);
  return card?.querySelector('.caption-content') ?? null;
}

function cssEscape(value: string): string {
  return typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(value) : value.replace(/["\\]/g, '\\$&');
}

export function collectExternalAndScriptEvidence(root: ParentNode, pageOrigin: string): {
  externalElements: Array<{ tag: string; attribute: string; value: string; namespace: string }>;
  scriptElements: number;
  eventAttributes: number;
  externalUrls: string[];
} {
  const externalElements: Array<{ tag: string; attribute: string; value: string; namespace: string }> = [];
  const externalUrls = new Set<string>();
  let scriptElements = 0;
  let eventAttributes = 0;

  root.querySelectorAll('script').forEach(() => {
    scriptElements += 1;
  });
  root.querySelectorAll('*').forEach((element) => {
    for (const attribute of Array.from(element.attributes)) {
      if (/^on[a-z]+$/.test(attribute.name.toLowerCase())) eventAttributes += 1;
      if (['href', 'src', 'xlink:href', 'poster', 'action', 'background'].includes(attribute.name.toLowerCase())) {
        try {
          const url = new URL(attribute.value, pageOrigin);
          if ((url.protocol === 'http:' || url.protocol === 'https:') && url.origin !== pageOrigin) {
            externalElements.push({ tag: element.localName, attribute: attribute.name, value: attribute.value, namespace: element.namespaceURI ?? '' });
            externalUrls.add(url.href);
          }
        } catch {
          // Relative and non-http values are safe in the rendered tree.
        }
      }
    }
  });

  return { externalElements, scriptElements, eventAttributes, externalUrls: [...externalUrls] };
}
