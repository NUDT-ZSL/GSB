import { projectFragmentTree, visibleTextFromCanon } from './cnml';
import type { CanonNode, FragmentRecord, LoadedCorpus } from './types';

const BLOCK_TAGS = new Set(['p', 'h2', 'h3', 'div', 'li']);

// 把规范树挂载为真实 DOM（全部通过 createElement/textContent 构造，
// 不经过 innerHTML 解析，因此不会引入序列化器补全的换行或属性）。
export function mountCanon(node: CanonNode): Node {
  if (node.type === 'text') {
    return document.createTextNode(node.value);
  }
  const element = document.createElement(node.tag);
  for (const [name, value] of node.attrs) element.setAttribute(name, value);
  for (const child of node.children) element.appendChild(mountCanon(child));
  return element;
}

export function renderBodyElement(fragment: FragmentRecord, corpus: LoadedCorpus): HTMLElement {
  const root = projectFragmentTree(fragment.body, corpus);
  return mountCanon(root) as HTMLElement;
}

// 真实 DOM 的节点树序列化：属性按名排序，结构与独立 oracle 对照同构。
export function domToCanonical(node: Node): CanonNode {
  if (node.nodeType === Node.TEXT_NODE) {
    return { type: 'text', value: node.nodeValue ?? '' };
  }
  const element = node as Element;
  const attrs: Array<[string, string]> = Array.from(element.attributes)
    .map((attr) => [attr.name, attr.value] as [string, string])
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  const children: CanonNode[] = [];
  for (const child of Array.from(element.childNodes)) {
    children.push(domToCanonical(child));
  }
  return { type: 'element', tag: element.tagName.toLowerCase(), attrs, children };
}

// 与 cnml.visibleTextFromCanon 同一投影规则，但遍历真实渲染 DOM。
export function visibleTextFromDom(root: Node): string {
  let out = '';
  const walk = (node: Node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      out += node.nodeValue ?? '';
      return;
    }
    const element = node as Element;
    const tag = element.tagName.toLowerCase();
    if (tag === 'br') {
      out += '\n';
      return;
    }
    for (const child of Array.from(node.childNodes)) walk(child);
    if (BLOCK_TAGS.has(tag)) out += '\n';
  };
  walk(root);
  return out.replace(/\n+$/, '');
}

export function canonVisibleText(root: CanonNode): string {
  return visibleTextFromCanon(root);
}

// 在离屏探针容器中逐个挂载片段，采集“首次真实呈现”的树与可见文本后立即移除。
export interface FidelitySample {
  id: string;
  tree: CanonNode;
  text: string;
  nativeInnerText: string;
}

export function sampleFragmentPresentation(
  fragment: FragmentRecord,
  corpus: LoadedCorpus,
  host: HTMLElement,
): FidelitySample {
  host.innerHTML = '';
  const body = renderBodyElement(fragment, corpus);
  host.appendChild(body);
  const tree = domToCanonical(body);
  const text = visibleTextFromDom(body);
  const nativeInnerText = body.innerText ?? '';
  host.removeChild(body);
  return { id: fragment.id, tree, text, nativeInnerText };
}
