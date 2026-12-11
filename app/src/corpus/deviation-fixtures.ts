import type { Fragment, StyleDeclaration, TrackedProp } from '../engine/types';

/**
 * 偏差专项夹具：分别构造三类偏差的“规范化前”原始语料，
 * 用于验证引擎的偏差归类与视图标注能力（要求 7）。
 * 这些片段不进入对外发布产物，仅服务于编辑器审计与测试。
 */

let orderSeed = 5000;

function rawDecl(
  prop: TrackedProp,
  value: string,
  source: StyleDeclaration['source'],
  extra: Partial<StyleDeclaration> = {},
): StyleDeclaration {
  return { prop, value, source, order: orderSeed++, ...extra };
}

/** 来源越界：内部/调试来源声明残留。 */
export function sourceOverreachFixture(): Fragment {
  return {
    fragmentId: 'dev-overreach',
    source: 'internal-token',
    root: {
      id: 'd10',
      tag: 'div',
      classList: ['wb-dev-overreach'],
      origin: 'internal-token',
      insertIndex: 1,
      inlineDecls: [
        rawDecl('color', '#7a0000', 'internal-token'),
        rawDecl('fontSize', '13px', 'debug-flag'),
      ],
      children: [],
    },
  };
}

/** 声明顺序依赖：同属性两条同优先级声明，靠出现顺序决胜。 */
export function orderDependencyFixture(): Fragment {
  return {
    fragmentId: 'dev-order',
    source: 'collaborator-snippet',
    root: {
      id: 'd20',
      tag: 'div',
      classList: ['wb-dev-order'],
      origin: 'collaborator-snippet',
      insertIndex: 2,
      inlineDecls: [
        rawDecl('fontSize', '14px', 'collaborator-snippet'),
        rawDecl('fontSize', '18px', 'collaborator-snippet'),
      ],
      children: [],
    },
  };
}

/** 条件类名未生效：带条件声明但元素缺少对应类名。 */
export function inactiveConditionFixture(): Fragment {
  return {
    fragmentId: 'dev-cond',
    source: 'external-questionbank',
    root: {
      id: 'd30',
      tag: 'div',
      classList: ['wb-dev-cond'],
      origin: 'external-questionbank',
      insertIndex: 3,
      inlineDecls: [
        rawDecl('paddingLeft', '20px', 'external-questionbank', {
          conditionClass: 'is-emph',
        }),
      ],
      children: [],
    },
  };
}
