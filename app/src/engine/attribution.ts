import { flatten, walkNodes, type FlatNode } from './traverse';
import { isConditionActive } from './normalize';
import type {
  AttributionDeviation,
  AttributionEntry,
  AttributionReport,
  ElementAttribution,
  Fragment,
  FragmentNode,
  StyleDeclaration,
  StyleSourceKind,
  TrackedProp,
  ViewId,
} from './types';
import { ALL_VIEWS, TRACKED_PROPS } from './types';

/**
 * 确定性归属引擎。
 * 不依赖浏览器 CSS 级联：在 JS 中复现“条件激活 -> 来源优先级 -> 稳定顺序”的裁定，
 * 使同一元素在三处视图得到完全一致的来源结论，且无需把声明整体内联进首屏。
 */

/** 来源优先级：数值越大优先级越高。编辑端基线最优先，内部来源不可直接对外。 */
const SOURCE_PRECEDENCE: Record<StyleSourceKind, number> = {
  'external-questionbank': 20,
  'collaborator-snippet': 10,
  'editor-base': 30,
  'rehomed-legal': 5,
  'internal-token': 0,
  'debug-flag': 0,
};

/** 四项属性在无任何声明时的确定性默认值。 */
const DEFAULT_VALUES: Record<TrackedProp, string> = {
  fontSize: '16px',
  lineHeight: 'normal',
  // 与编辑端基线 base.css 的正文墨色保持同一取值。
  color: '#1a1a1a',
  paddingLeft: '0px',
};

/** 可继承属性：字号、行距、颜色沿继承链传递；缩进不继承。 */
const INHERITABLE: ReadonlySet<TrackedProp> = new Set([
  'fontSize',
  'lineHeight',
  'color',
]);

interface InheritedValue {
  value: string;
  source: StyleSourceKind;
  fromElementId: string;
}

interface ResolveOutput {
  entry: AttributionEntry;
  /** 裁定时观察到的偏差（原始级联问题），规范化后产物仍保留证据。 */
  deviations: AttributionDeviation[];
}

function activeDeclarations(
  node: FragmentNode,
  prop: TrackedProp,
  view: ViewId,
): StyleDeclaration[] {
  return node.inlineDecls.filter((declaration) => {
    if (declaration.prop !== prop) {
      return false;
    }
    if (declaration.viewScope !== undefined && declaration.viewScope !== view) {
      return false;
    }
    if (
      declaration.conditionClass !== undefined &&
      !isConditionActive(node, declaration.conditionClass)
    ) {
      return false;
    }
    return true;
  });
}

/** 来源越界检测：内部/调试来源在规范化后仍残留即越界（正常构建中应为空）。 */
function detectOverreach(
  node: FragmentNode,
  prop: TrackedProp,
  view: ViewId,
): AttributionDeviation | undefined {
  const illegal = node.inlineDecls.find(
    (declaration) =>
      declaration.prop === prop &&
      (declaration.source === 'internal-token' || declaration.source === 'debug-flag'),
  );
  if (illegal === undefined) {
    return undefined;
  }
  return {
    elementId: node.id,
    prop,
    category: 'source-overreach',
    views: [view],
    expected: { source: 'editor-base' },
    actual: { source: illegal.source, value: illegal.value },
    reason: `声明来源 ${illegal.source} 越界进入对外样式裁定`,
  };
}
/** 声明顺序依赖检测：同属性存在多个同优先级来源声明，靠出现顺序决胜。 */
function detectOrderDependency(
  node: FragmentNode,
  candidates: StyleDeclaration[],
  view: ViewId,
): AttributionDeviation | undefined {
  if (candidates.length < 2) {
    return undefined;
  }
  const topPrecedence = Math.max(...candidates.map((candidate) => SOURCE_PRECEDENCE[candidate.source]));
  const tied = candidates.filter(
    (candidate) => SOURCE_PRECEDENCE[candidate.source] === topPrecedence,
  );
  if (tied.length < 2) {
    return undefined;
  }
  const winner = [...tied].sort((a, b) => a.order - b.order)[0]!;
  return {
    elementId: node.id,
    prop: winner.prop,
    category: 'declaration-order-dependency',
    views: [view],
    expected: { source: winner.source, value: winner.value },
    actual: { source: winner.source, value: winner.value },
    reason: `同优先级声明 ${tied.length} 条，按出现顺序 #${winner.order} 决胜`,
  };
}

/** 条件类名未生效检测：元素上存在带条件的同属性声明但条件未激活。 */
function detectInactiveCondition(
  node: FragmentNode,
  prop: TrackedProp,
  view: ViewId,
): AttributionDeviation | undefined {
  const inactive = node.inlineDecls.find(
    (declaration) =>
      declaration.prop === prop &&
      declaration.conditionClass !== undefined &&
      !isConditionActive(node, declaration.conditionClass),
  );
  if (inactive === undefined || inactive.conditionClass === undefined) {
    return undefined;
  }
  return {
    elementId: node.id,
    prop,
    category: 'conditional-class-inactive',
    views: [view],
    expected: { source: inactive.source, value: inactive.value },
    actual: { source: 'editor-base', value: DEFAULT_VALUES[prop] },
    reason: `条件类名 ${inactive.conditionClass} 在当前元素未激活，声明不生效`,
  };
}

function pickWinner(candidates: StyleDeclaration[]): StyleDeclaration | undefined {
  if (candidates.length === 0) {
    return undefined;
  }
  return [...candidates].sort((a, b) => {
    const precedenceDelta = SOURCE_PRECEDENCE[b.source] - SOURCE_PRECEDENCE[a.source];
    if (precedenceDelta !== 0) {
      return precedenceDelta;
    }
    return a.order - b.order;
  })[0];
}

function resolveForView(
  flat: FlatNode[],
  view: ViewId,
): { entries: Map<string, AttributionEntry[]>; deviations: AttributionDeviation[] } {
  const entries = new Map<string, AttributionEntry[]>();
  const deviations: AttributionDeviation[] = [];
  const inheritedByElement = new Map<string, Map<TrackedProp, InheritedValue>>();

  const parentMap = new Map<string, FragmentNode | undefined>();
  for (const item of flat) {
    parentMap.set(item.node.id, item.parent);
  }

  const nearestAncestorValue = (
    node: FragmentNode | undefined,
    prop: TrackedProp,
  ): InheritedValue | undefined => {
    let current = node === undefined ? undefined : parentMap.get(node.id);
    while (current !== undefined) {
      const inherited = inheritedByElement.get(current.id)?.get(prop);
      if (inherited !== undefined) {
        return inherited;
      }
      current = parentMap.get(current.id);
    }
    return undefined;
  };

  for (const item of flat) {
    const { node } = item;
    const elementEntries: AttributionEntry[] = [];
    const ownInherited = new Map<TrackedProp, InheritedValue>();

    for (const prop of TRACKED_PROPS) {
      const output: ResolveOutput = {
        entry: {
          elementId: node.id,
          prop,
          effectiveValue: DEFAULT_VALUES[prop],
          winningSource: 'editor-base',
          candidates: [],
          inherited: false,
          fallback: 'default',
          views: [view],
        },
        deviations: [],
      };

      const overreach = detectOverreach(node, prop, view);
      if (overreach !== undefined) {
        deviations.push(overreach);
      }
      const inactive = detectInactiveCondition(node, prop, view);
      if (inactive !== undefined) {
        deviations.push(inactive);
      }

      const candidates = activeDeclarations(node, prop, view);
      const orderDeviation = detectOrderDependency(node, candidates, view);
      if (orderDeviation !== undefined) {
        deviations.push(orderDeviation);
      }

      const winner = pickWinner(candidates);
      if (winner !== undefined) {
        output.entry.effectiveValue = winner.value;
        output.entry.winningSource = winner.source;
        output.entry.candidates = candidates;
        output.entry.fallback = 'explicit';
        ownInherited.set(prop, {
          value: winner.value,
          source: winner.source,
          fromElementId: node.id,
        });
      } else if (INHERITABLE.has(prop)) {
        const ancestor = nearestAncestorValue(node, prop);
        if (ancestor !== undefined) {
          output.entry.effectiveValue = ancestor.value;
          output.entry.winningSource = ancestor.source;
          output.entry.inherited = true;
          output.entry.inheritedFrom = ancestor.fromElementId;
          output.entry.fallback = 'inherit';
          ownInherited.set(prop, ancestor);
        } else {
          output.entry.candidates = candidates;
        }
      } else {
        output.entry.candidates = candidates;
      }

      elementEntries.push(output.entry);
    }

    inheritedByElement.set(node.id, ownInherited);
    entries.set(node.id, elementEntries);
  }

  return { entries, deviations };
}

function mergeDeviations(perView: AttributionDeviation[]): AttributionDeviation[] {
  const merged = new Map<string, AttributionDeviation>();
  for (const deviation of perView) {
    const key = `${deviation.elementId}|${deviation.prop}|${deviation.category}`;
    const existing = merged.get(key);
    if (existing === undefined) {
      merged.set(key, { ...deviation, views: [...deviation.views] });
    } else {
      for (const view of deviation.views) {
        if (!existing.views.includes(view)) {
          existing.views.push(view);
        }
      }
    }
  }
  return [...merged.values()];
}

export interface AttribOutput {
  report: AttributionReport;
  byView: Record<ViewId, Map<string, AttributionEntry[]>>;
}

export function attributeFragments(
  fragments: Fragment[],
  corpusId: string,
): AttribOutput {
  const flat = flatten(fragments);
  const byView = {} as Record<ViewId, Map<string, AttributionEntry[]>>;
  const rawDeviations: AttributionDeviation[] = [];

  for (const view of ALL_VIEWS) {
    const resolved = resolveForView(flat, view);
    byView[view] = resolved.entries;
    rawDeviations.push(...resolved.deviations);
  }

  const elements: ElementAttribution[] = [];
  let crossViewFlipElements = 0;
  for (const item of flat) {
    for (const view of ALL_VIEWS) {
      elements.push({
        elementId: item.node.id,
        tag: item.node.tag,
        view,
        entries: byView[view]!.get(item.node.id)!,
      });
    }
    const baseline = byView['catalog']!.get(item.node.id)!;
    for (const view of ['article', 'formula'] as const) {
      const other = byView[view]!.get(item.node.id)!;
      const flipped = baseline.some((entry, index) => {
        const compared = other[index]!;
        return (
          entry.winningSource !== compared.winningSource ||
          entry.effectiveValue !== compared.effectiveValue
        );
      });
      if (flipped) {
        crossViewFlipElements += 1;
      }
    }
  }

  const { elementCount, textNodeCount, emptyFragmentCount } = (() => {
    let elements = 0;
    let texts = 0;
    let empties = 0;
    for (const fragment of fragments) {
      if (fragment.root.children.length === 0 && fragment.root.tag !== '#text') {
        empties += 1;
      }
    }
    walkNodes(fragments, (node) => {
      if (node.tag === '#text') {
        texts += 1;
      } else {
        elements += 1;
      }
    });
    return { elementCount: elements, textNodeCount: texts, emptyFragmentCount: empties };
  })();

  return {
    report: {
      corpusId,
      generatedAt: new Date(0).toISOString(),
      elements,
      deviations: mergeDeviations(rawDeviations),
      stats: {
        fragmentCount: fragments.length,
        elementCount,
        textNodeCount,
        emptyFragmentCount,
        mismatchedElements: 0,
        crossViewFlipElements,
      },
    },
    byView,
  };
}
