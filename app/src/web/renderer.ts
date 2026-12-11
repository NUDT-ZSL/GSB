import type { Fragment, FragmentNode, TrackedProp, ViewId } from '../engine/types';
import type { ElementStyleValue } from '../engine/css-gen';

/**
 * 渲染器：仅输出结构与 data-wb-id 稳定标识，不输出任何内联 style。
 * 所有受管排版属性都由外部 workbook-attribution.css 承载，
 * 同一 data-wb-id 在三处视图命中同一规则 -> 跨视图零翻转。
 */

declare global {
  interface Window {
    __WB_ATTRIBUTION_READY__?: boolean;
  }
}

function renderNode(
  node: FragmentNode,
  classById: Map<string, Partial<Record<TrackedProp, string>>>,
): Node {
  if (node.tag === '#text') {
    return document.createTextNode(node.text ?? '');
  }
  const element = document.createElement(node.tag);
  element.setAttribute('data-wb-id', node.id);
  const utilityClasses = Object.values(classById.get(node.id) ?? {});
  const classNames = [...node.classList, ...utilityClasses];
  if (classNames.length > 0) {
    element.setAttribute('class', classNames.join(' '));
  }
  for (const child of node.children) {
    element.appendChild(renderNode(child, classById));
  }
  return element;
}

export function renderFragments(
  fragments: Fragment[],
  host: HTMLElement,
  view: ViewId,
  elementValues: ElementStyleValue[],
): void {
  host.setAttribute('data-view', view);
  host.replaceChildren();
  const classById = new Map(
    elementValues.map((item) => [item.elementId, item.classes]),
  );
  for (const fragment of fragments) {
    const wrapper = document.createElement('div');
    wrapper.setAttribute('data-fragment', fragment.fragmentId);
    wrapper.appendChild(renderNode(fragment.root, classById));
    host.appendChild(wrapper);
  }
  window.__WB_ATTRIBUTION_READY__ = true;
}
