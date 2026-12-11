import type { Fragment, FragmentNode } from './types';

/** 深度优先遍历全部节点（含文本节点），保证每个节点都被显式裁定。 */
export function walkNodes(
  fragments: Fragment[],
  visitor: (node: FragmentNode, parent: FragmentNode | undefined, depth: number) => void,
): void {
  const visit = (
    node: FragmentNode,
    parent: FragmentNode | undefined,
    depth: number,
  ): void => {
    visitor(node, parent, depth);
    for (const child of node.children) {
      visit(child, node, depth + 1);
    }
  };
  for (const fragment of fragments) {
    visit(fragment.root, undefined, 0);
  }
}

export interface FlatNode {
  node: FragmentNode;
  parent: FragmentNode | undefined;
  fragmentId: string;
  depth: number;
}

/** 扁平化节点并建立父索引；顺序按稳定标识排序，消除乱序插入影响。 */
export function flatten(fragments: Fragment[]): FlatNode[] {
  const flat: FlatNode[] = [];
  for (const fragment of fragments) {
    const visit = (
      node: FragmentNode,
      parent: FragmentNode | undefined,
      depth: number,
    ): void => {
      flat.push({ node, parent, fragmentId: fragment.fragmentId, depth });
      for (const child of node.children) {
        visit(child, node, depth + 1);
      }
    };
    visit(fragment.root, undefined, 0);
  }
  flat.sort((a, b) => a.node.id.localeCompare(b.node.id, 'en'));
  return flat;
}

export function countElements(fragments: Fragment[]): {
  elementCount: number;
  textNodeCount: number;
  emptyFragmentCount: number;
} {
  let elementCount = 0;
  let textNodeCount = 0;
  let emptyFragmentCount = 0;
  for (const fragment of fragments) {
    if (fragment.root.children.length === 0 && fragment.root.tag !== '#text') {
      emptyFragmentCount += 1;
    }
  }
  walkNodes(fragments, (node) => {
    if (node.tag === '#text') {
      textNodeCount += 1;
    } else {
      elementCount += 1;
    }
  });
  return { elementCount, textNodeCount, emptyFragmentCount };
}
