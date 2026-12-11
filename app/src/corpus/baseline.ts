import type {
  Fragment,
  FragmentNode,
  StyleDeclaration,
  StyleSourceKind,
  TrackedProp,
} from '../engine/types';

/**
 * 基准语料：刻意覆盖题目列举的全部不整齐形态。
 * - 深层嵌套容器（f-nest）
 * - 内联声明（f-inline）
 * - 条件类名（f-cond / f-tip）
 * - 重复类名（f-dup-a / f-dup-b，同一类名在不同来源重复出现）
 * - 空片段（f-empty）
 * - 仅含单个文本节点的片段（f-text-only）
 * - 混入内部构建来源（f-internal，含设计令牌与调试开关，须在对外产物剥离）
 */

let orderCounter = 0;
const nextOrder = () => orderCounter++;

function decl(
  prop: TrackedProp,
  value: string,
  source: StyleSourceKind,
  extra: Partial<StyleDeclaration> = {},
): StyleDeclaration {
  return { prop, value, source, order: nextOrder(), ...extra };
}

function el(
  id: string,
  tag: string,
  classList: string[],
  origin: StyleSourceKind,
  children: FragmentNode[] = [],
  inlineDecls: StyleDeclaration[] = [],
  text?: string,
): FragmentNode {
  return {
    id,
    tag,
    classList,
    inlineDecls,
    children,
    text,
    origin,
    insertIndex: Number(id.replace(/\D/g, '')) || 0,
  };
}

function text(id: string, text: string, origin: StyleSourceKind): FragmentNode {
  return {
    id,
    tag: '#text',
    classList: [],
    inlineDecls: [],
    children: [],
    text,
    origin,
    insertIndex: Number(id.replace(/\D/g, '')) || 0,
  };
}

export function buildBaselineFragments(): Fragment[] {
  orderCounter = 0;

  // f-nest：外部题库的深层嵌套容器，三层元素各带排版声明。
  const nest: Fragment = {
    fragmentId: 'f-nest',
    source: 'external-questionbank',
    root: el(
      'e10',
      'section',
      ['wb-problem', 'depth-outer'],
      'external-questionbank',
      [
        el('e11', 'div', ['wb-problem__body'], 'external-questionbank', [
          el(
            'e12',
            'p',
            ['wb-problem__lead'],
            'external-questionbank',
            [text('e12t', '已知函数 f(x) 在区间 [0,1] 上连续。', 'external-questionbank')],
            [decl('fontSize', '15px', 'external-questionbank')],
          ),
        ]),
      ],
      [decl('lineHeight', '1.7', 'external-questionbank')],
    ),
  };

  // f-inline：协作方片段，关键声明以内联 style 形式出现。
  const inline: Fragment = {
    fragmentId: 'f-inline',
    source: 'collaborator-snippet',
    root: el(
      'e20',
      'div',
      ['wb-solution'],
      'collaborator-snippet',
      [
        el(
          'e21',
          'p',
          ['wb-solution__step'],
          'collaborator-snippet',
          [text('e21t', '解：由连续性可知极限存在。', 'collaborator-snippet')],
          [
            decl('color', '#1f3a5f', 'collaborator-snippet'),
            decl('paddingLeft', '12px', 'collaborator-snippet'),
          ],
        ),
      ],
      [decl('fontSize', '16px', 'collaborator-snippet')],
    ),
  };

  // f-cond：条件类名。is-emph 仅在编辑端/正文生效，目录视图不具备该类。
  const cond: Fragment = {
    fragmentId: 'f-cond',
    source: 'collaborator-snippet',
    root: el(
      'e30',
      'aside',
      ['wb-callout'],
      'collaborator-snippet',
      [
        el(
          'e31',
          'p',
          ['wb-callout__text', 'is-emph'],
          'collaborator-snippet',
          [text('e31t', '注意：端点处需单独讨论。', 'collaborator-snippet')],
          [
            decl('color', '#b3261e', 'collaborator-snippet', {
              conditionClass: 'is-emph',
            }),
          ],
        ),
      ],
      [decl('paddingLeft', '8px', 'collaborator-snippet')],
    ),
  };

  // f-tip：提示框，条件类名 is-emph 在目录视图缺失 -> 条件未生效偏差场景，
  // 经规范化后三处视图统一为确定来源（不允许跨视图翻转）。
  const tip: Fragment = {
    fragmentId: 'f-tip',
    source: 'external-questionbank',
    root: el(
      'e40',
      'div',
      ['wb-tip'],
      'external-questionbank',
      [
        el(
          'e41',
          'p',
          ['wb-tip__line'],
          'external-questionbank',
          [text('e41t', '提示：可先验证单调有界。', 'external-questionbank')],
          [
            decl('color', '#0b6b3a', 'external-questionbank', {
              conditionClass: 'is-emph',
            }),
            decl('lineHeight', '1.5', 'external-questionbank'),
          ],
        ),
      ],
    ),
  };

  // f-dup-a / f-dup-b：重复类名 wb-dup，由两个不同来源先后回填。
  const dupA: Fragment = {
    fragmentId: 'f-dup-a',
    source: 'external-questionbank',
    root: el(
      'e50',
      'div',
      ['wb-dup'],
      'external-questionbank',
      [
        el(
          'e51',
          'span',
          ['wb-dup__inner'],
          'external-questionbank',
          [text('e51t', '重复类名片段 A。', 'external-questionbank')],
          [decl('fontSize', '14px', 'external-questionbank')],
        ),
      ],
      [decl('lineHeight', '1.6', 'external-questionbank')],
    ),
  };

  const dupB: Fragment = {
    fragmentId: 'f-dup-b',
    source: 'collaborator-snippet',
    root: el(
      'e52',
      'div',
      ['wb-dup'],
      'collaborator-snippet',
      [
        el(
          'e53',
          'span',
          ['wb-dup__inner'],
          'collaborator-snippet',
          [text('e53t', '重复类名片段 B。', 'collaborator-snippet')],
          [decl('fontSize', '17px', 'collaborator-snippet')],
        ),
      ],
      [decl('lineHeight', '1.8', 'collaborator-snippet')],
    ),
  };

  // f-empty：空片段，容器无任何后代，仍须得到确定归属结论。
  const empty: Fragment = {
    fragmentId: 'f-empty',
    source: 'collaborator-snippet',
    root: el('e60', 'div', ['wb-spacer', 'is-empty'], 'collaborator-snippet', [], [
      decl('paddingLeft', '24px', 'collaborator-snippet'),
    ]),
  };

  // f-text-only：仅含单个文本节点的片段，无元素级声明，须显式记录继承/默认。
  const textOnly: Fragment = {
    fragmentId: 'f-text-only',
    source: 'external-questionbank',
    root: el('e70', 'p', ['wb-plain'], 'external-questionbank', [
      text('e70t', '单文本节点片段：定理叙述从略。', 'external-questionbank'),
    ]),
  };

  // f-internal：内部构建来源，混入设计令牌与调试开关；其合法排版声明将被
  // 重新归属（rehomed-legal），内部令牌/调试声明在对外产物中必须为零命中。
  const internal: Fragment = {
    fragmentId: 'f-internal',
    source: 'internal-token',
    root: el(
      'e80',
      'section',
      ['wb-internal-block', 'debug-trace'],
      'internal-token',
      [
        el(
          'e81',
          'p',
          ['wb-internal-block__line'],
          'internal-token',
          [text('e81t', '内部构建块：合法排版与内部令牌混杂。', 'internal-token')],
          [
            decl('fontSize', '15px', 'internal-token'),
            decl('lineHeight', '1.65', 'internal-token'),
            decl('color', 'var(--wb-internal-ink-palette)', 'internal-token'),
            decl('paddingLeft', 'var(--wb-internal-spacing-scale)', 'internal-token'),
          ],
        ),
      ],
      [
        decl('color', 'var(--wb-debug-outline)', 'debug-flag'),
        decl('fontSize', 'var(--wb-debug-force-condensed)', 'debug-flag'),
      ],
    ),
  };

  return [nest, inline, cond, tip, dupA, dupB, empty, textOnly, internal];
}
