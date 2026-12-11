/**
 * 领域模型：练习册片段语料、样式声明与逐元素归属结论。
 * 该模块不依赖 DOM，可同时在 Node（Vitest / 构建期）与浏览器中运行。
 */

/** 三处视图标识。 */
export type ViewId = 'catalog' | 'article' | 'formula';

export const ALL_VIEWS: readonly ViewId[] = ['catalog', 'article', 'formula'];

/** 受逐元素核定的四项可见排版属性。 */
export type TrackedProp = 'fontSize' | 'lineHeight' | 'color' | 'paddingLeft';

export const TRACKED_PROPS: readonly TrackedProp[] = [
  'fontSize',
  'lineHeight',
  'color',
  'paddingLeft',
];

/**
 * 样式来源。前四类为允许对外发布的合法来源；internal* 两类仅存在于编辑端，
 * 其内部设计令牌与调试开关声明不得出现在对外托管产物中。
 */
export type StyleSourceKind =
  | 'external-questionbank'
  | 'collaborator-snippet'
  | 'editor-base'
  | 'rehomed-legal'
  | 'internal-token'
  | 'debug-flag';

/** 单条样式声明（属性 -> 规范化取值），并带来源与原始顺序。 */
export interface StyleDeclaration {
  prop: TrackedProp;
  value: string;
  source: StyleSourceKind;
  /** 该声明在输入片段中的出现顺序，用于识别声明顺序依赖。 */
  order: number;
  /** 条件类名：声明仅在元素具备该类名（且视图上下文满足）时生效。 */
  conditionClass?: string;
  /** 仅在指定视图生效；缺省表示三处视图均生效。 */
  viewScope?: ViewId;
}

/** 片段中的一个节点：元素或裸文本节点。 */
export interface FragmentNode {
  /** 稳定标识，归属清单按此逐元素对齐。 */
  id: string;
  /** 元素标签；文本节点为 '#text'，空片段容器为正常元素但无后代。 */
  tag: string;
  classList: string[];
  /** 内联 style 字符串解析出的声明（来源为片段导入方）。 */
  inlineDecls: StyleDeclaration[];
  children: FragmentNode[];
  /** 仅含单个文本节点时的文本内容。 */
  text?: string;
  /** 该节点所属导入片段的来源。 */
  origin: StyleSourceKind;
  /** 节点在原始语料中的插入序号（乱序插入语料用）。 */
  insertIndex: number;
}

/** 导入片段（语料最小单位），形态覆盖嵌套/内联/条件/空/单文本等。 */
export interface Fragment {
  fragmentId: string;
  source: StyleSourceKind;
  root: FragmentNode;
}

/** 单元素单属性的归属结论。 */
export interface AttributionEntry {
  elementId: string;
  prop: TrackedProp;
  /** 实际生效取值（规范化后）。 */
  effectiveValue: string;
  /** 实际生效声明的来源。 */
  winningSource: StyleSourceKind;
  /** 归属依据：参与裁定的全部声明（按裁定顺序）。 */
  candidates: StyleDeclaration[];
  /** 是否由继承得到（非本元素直接声明）。 */
  inherited: boolean;
  /** 继承自哪个元素（inherited 为 true 时存在）。 */
  inheritedFrom?: string;
  /** 空片段 / 单文本节点等无自身声明时，仍显式给出结论，不静默沿用。 */
  fallback: 'default' | 'inherit' | 'explicit';
  views: ViewId[];
}

/** 一个元素在某视图下的完整归属结果。 */
export interface ElementAttribution {
  elementId: string;
  tag: string;
  view: ViewId;
  entries: AttributionEntry[];
}

/** 偏差类别（要求 7）。 */
export type DeviationCategory =
  | 'source-overreach'
  | 'declaration-order-dependency'
  | 'conditional-class-inactive';

export interface AttributionDeviation {
  elementId: string;
  prop: TrackedProp;
  category: DeviationCategory;
  views: ViewId[];
  /** 证据：期望来源/取值与实际来源/取值。 */
  expected: { source: StyleSourceKind; value?: string };
  actual: { source: StyleSourceKind; value: string };
  reason: string;
}

/** 独立核定清单中单个元素的期望值。 */
export interface ReferenceExpectation {
  elementId: string;
  view: ViewId;
  props: Partial<Record<TrackedProp, { value: string; source: StyleSourceKind }>>;
}

/** 逐元素独立核定的声明来源清单（随题输入，手工核定，独立于引擎实现）。 */
export interface ReferenceManifest {
  manifestVersion: string;
  corpusId: string;
  expectations: ReferenceExpectation[];
}

/** 内部设计令牌与调试开关名称清单（随题输入）。 */
export interface InternalNamesManifest {
  manifestVersion: string;
  designTokens: string[];
  debugFlags: string[];
}

/** 一次归属裁定的整体输出。 */
export interface AttributionReport {
  corpusId: string;
  generatedAt: string;
  elements: ElementAttribution[];
  deviations: AttributionDeviation[];
  stats: {
    fragmentCount: number;
    elementCount: number;
    textNodeCount: number;
    emptyFragmentCount: number;
    mismatchedElements: number;
    crossViewFlipElements: number;
  };
}
