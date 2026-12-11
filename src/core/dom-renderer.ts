import { HTML_NAMESPACE } from './markup.js';
import type { AdjudicationResult, CaptionFragment, SerializedNode } from './types.js';

export function renderSerializedNode(node: SerializedNode): Node {
  if (node.nodeType === 'text') {
    return document.createTextNode(node.text);
  }

  const element = node.namespace === HTML_NAMESPACE
    ? document.createElement(node.tag)
    : document.createElementNS(node.namespace, node.tag);

  for (const [name, value] of Object.entries(node.attrs)) {
    element.setAttribute(name, value);
  }
  for (const child of node.children) {
    element.appendChild(renderSerializedNode(child));
  }
  return element;
}

export function renderCaptionDocument(result: AdjudicationResult): HTMLElement {
  return renderSerializedNode(result.document.root) as HTMLElement;
}

export function createFragmentCard(fragment: CaptionFragment, result: AdjudicationResult): HTMLElement {
  const card = document.createElement('article');
  card.className = `fragment-card verdict-${result.verdict} carrier-${fragment.carrier} kind-${fragment.kind}`;
  card.dataset.fragmentId = fragment.id;
  card.dataset.verdict = result.verdict;
  card.dataset.carrier = fragment.carrier;
  card.dataset.kind = fragment.kind;
  card.dataset.fingerprint = result.fingerprint;

  const header = document.createElement('header');
  header.className = 'fragment-card-header';
  const identity = document.createElement('div');
  identity.className = 'fragment-identity';
  const id = document.createElement('h3');
  id.className = 'fragment-id';
  id.textContent = fragment.id;
  const meta = document.createElement('p');
  meta.className = 'fragment-meta';
  meta.textContent = `${fragment.partner} · 图版 ${fragment.figureNo} · 承载位 ${carrierLabel(fragment.carrier)}`;
  identity.append(id, meta);

  const badge = document.createElement('span');
  badge.className = `verdict-badge verdict-badge-${result.verdict}`;
  badge.textContent = verdictLabel(result.verdict);
  header.append(identity, badge);

  const body = document.createElement('div');
  body.className = 'fragment-card-body';
  body.appendChild(renderCaptionDocument(result));

  const evidence = document.createElement('div');
  evidence.className = 'fragment-evidence';
  if (result.issues.length === 0) {
    const ok = document.createElement('p');
    ok.className = 'clean-ownership';
    ok.textContent = `归属闭合：公式根 ${result.document.mathRoots.length} 个、SVG 命名空间根 ${result.document.svgRoots.length} 个、段落 ${result.document.paragraphCount} 个；无命中问题。`;
    evidence.appendChild(ok);
  } else {
    const list = document.createElement('ul');
    list.className = 'issue-list';
    for (const issue of result.issues) {
      const item = document.createElement('li');
      item.className = `issue-item category-${issue.category} severity-${issue.severity}`;
      const title = document.createElement('strong');
      title.textContent = `[${categoryLabel(issue.category)}] ${issue.code}`;
      const message = document.createElement('p');
      message.textContent = issue.message;
      const location = document.createElement('code');
      location.className = 'issue-location';
      location.textContent = `${issue.location.path} · 第 ${issue.location.line} 行第 ${issue.location.column} 列 · 偏移 ${issue.location.offsetStart}-${issue.location.offsetEnd} · ${issue.location.token}`;
      const suggestion = document.createElement('p');
      suggestion.className = 'issue-suggestion';
      suggestion.textContent = `合作机构修正：${issue.suggestion}`;
      item.append(title, message, location, suggestion);
      list.appendChild(item);
    }
    evidence.appendChild(list);
  }

  card.append(header, body, evidence);
  return card;
}

export function verdictLabel(verdict: AdjudicationResult['verdict']): string {
  if (verdict === 'public') return '公开';
  if (verdict === 'rewrite') return '改写后公开';
  return '退回';
}

export function carrierLabel(carrier: CaptionFragment['carrier']): string {
  switch (carrier) {
    case 'body':
      return '正文说明区';
    case 'formula':
      return '公式记号区';
    case 'figure':
      return '图版与图例位';
    case 'legend':
      return '图例位';
    case 'inline':
      return '行内补充说明位';
  }
}

export function categoryLabel(category: string): string {
  switch (category) {
    case 'math-nested-markup':
      return '数学标记内嵌套标记';
    case 'foreign-namespace-element':
      return '外来命名空间元素';
    case 'event-attribute':
      return '事件属性/脚本活动';
    case 'link-writing':
      return '链接写法';
    default:
      return category;
  }
}
