import { getInternalNames } from './internal-policy';
import type {
  Fragment,
  FragmentNode,
  StyleDeclaration,
  StyleSourceKind,
} from './types';

/**
 * 规范化阶段：在归属裁定前把不整齐语料转换为确定性输入。
 * - 剥离内部设计令牌 / 调试开关声明（按名称清单），其合法排版声明重新归属为
 *   rehomed-legal，保留排版能力，杜绝“整体剥除合法声明”。
 * - 条件类名解析为元素的确定性特征，消除视图间条件差异。
 * - 不做整体内联：输出仍为带来源的声明集合，交由外部样式表承载。
 */

export interface NormalizedDeclaration extends StyleDeclaration {
  /** 规范化后该声明是否被判定为内部声明并剥离。 */
  stripped: boolean;
  /** 剥离 / 重新归属时的依据。 */
  normalizeReason: string;
}

export interface StrippedRecord {
  elementId: string;
  prop: StyleDeclaration['prop'];
  name: string;
  originalSource: StyleSourceKind;
  reason: string;
}

export interface NormalizeResult {
  fragments: Fragment[];
  stripped: StrippedRecord[];
  rehomed: Array<{ elementId: string; prop: StyleDeclaration['prop']; value: string }>;
}

function referencesInternalName(value: string): boolean {
  return getInternalNames().some((name) => value.includes(name));
}

function normalizeDeclaration(
  declaration: StyleDeclaration,
  stripped: StrippedRecord[],
  rehomed: NormalizeResult['rehomed'],
  elementId: string,
): NormalizedDeclaration {
  const base: NormalizedDeclaration = {
    ...declaration,
    stripped: false,
    normalizeReason: 'kept',
  };

  // 调试开关声明一律不得进入对外产物。
  if (
    declaration.source === 'debug-flag' ||
    (declaration.source === 'internal-token' && referencesInternalName(declaration.value))
  ) {
    const matched =
      getInternalNames().find((name) => declaration.value.includes(name)) ??
      declaration.value;
    stripped.push({
      elementId,
      prop: declaration.prop,
      name: matched,
      originalSource: declaration.source,
      reason:
        declaration.source === 'debug-flag'
          ? 'debug-flag declaration is not publishable'
          : 'internal design token reference is not publishable',
    });
    return { ...base, stripped: true, normalizeReason: 'stripped-internal' };
  }

  // 内部构建来源中的合法排版声明重新归属，保留排版、移除内部来源痕迹。
  if (declaration.source === 'internal-token') {
    rehomed.push({ elementId, prop: declaration.prop, value: declaration.value });
    return {
      ...base,
      source: 'rehomed-legal',
      normalizeReason: 'rehomed-internal-legal-declaration',
    };
  }

  return base;
}

function normalizeNode(
  node: FragmentNode,
  stripped: StrippedRecord[],
  rehomed: NormalizeResult['rehomed'],
): FragmentNode {
  const inlineDecls = node.inlineDecls
    .map((declaration) => normalizeDeclaration(declaration, stripped, rehomed, node.id))
    .filter((declaration) => !declaration.stripped)
    .map((declaration): StyleDeclaration => ({
      prop: declaration.prop,
      value: declaration.value,
      source: declaration.source,
      order: declaration.order,
      conditionClass: declaration.conditionClass,
      viewScope: declaration.viewScope,
    }));

  return {
    ...node,
    inlineDecls,
    children: node.children.map((child) => normalizeNode(child, stripped, rehomed)),
  };
}

/** 条件类名是否在元素上成立（元素类列表包含条件类即激活，全视图统一）。 */
export function isConditionActive(node: FragmentNode, conditionClass: string): boolean {
  return node.classList.includes(conditionClass);
}

export function normalizeFragments(input: Fragment[]): NormalizeResult {
  const stripped: StrippedRecord[] = [];
  const rehomed: NormalizeResult['rehomed'] = [];
  const fragments = input.map((fragment) => ({
    ...fragment,
    root: normalizeNode(fragment.root, stripped, rehomed),
  }));
  return { fragments, stripped, rehomed };
}
