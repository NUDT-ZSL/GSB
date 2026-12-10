import type { SafeElementNode, SafeNode } from '../core/types.js';

export function renderSafeNode(node: SafeNode, ownerDocument: Document): Node {
  if (node.kind === 'text') {
    return ownerDocument.createTextNode(node.value);
  }

  const element = ownerDocument.createElement(node.tag);
  for (const [name, value] of Object.entries(node.attributes)) {
    element.setAttribute(name, value);
  }
  for (const child of node.children) {
    element.appendChild(renderSafeNode(child, ownerDocument));
  }
  return element;
}

export function renderFragmentTree(tree: SafeNode[], ownerDocument: Document): HTMLElement {
  const elements = tree.filter((node): node is SafeElementNode => node.kind === 'element');
  const root = elements[0];
  if (!root) {
    const fallback = ownerDocument.createElement('span');
    fallback.className = 'obs-fragment';
    for (const node of tree) fallback.appendChild(renderSafeNode(node, ownerDocument));
    return fallback;
  }
  return renderSafeNode(root, ownerDocument) as HTMLElement;
}
