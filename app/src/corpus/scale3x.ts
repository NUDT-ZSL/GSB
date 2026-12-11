import type {
  Fragment,
  FragmentNode,
  StyleDeclaration,
  StyleSourceKind,
  TrackedProp,
} from '../engine/types';

/**
 * 三倍语料生成器：在基准三倍的片段/元素规模下，额外注入
 * - 重复类名回填（同一类名被多来源片段重复使用）
 * - 乱序插入（insertIndex 与数组顺序解耦，引擎须按稳定标识而非数组下标裁定）
 * 语料形态覆盖不缩减：每批都包含嵌套、内联、条件类名、空片段、单文本节点与内部来源。
 */

const LEGAL_SOURCES: StyleSourceKind[] = [
  'external-questionbank',
  'collaborator-snippet',
];

const FONT_SIZES = ['13px', '14px', '15px', '16px', '17px', '18px'];
const LINE_HEIGHTS = ['1.4', '1.5', '1.6', '1.7', '1.8'];
const COLORS = ['#1f3a5f', '#0b6b3a', '#b3261e', '#4a4a4a', '#2d3047'];
const INDENTS = ['0px', '8px', '12px', '16px', '24px'];

/** 确定性伪随机，保证 3x 语料在各构建间可复现。 */
function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function pick<T>(rand: () => number, values: readonly T[]): T {
  return values[Math.floor(rand() * values.length)]!;
}

interface GenContext {
  rand: () => number;
  order: () => number;
  seq: () => number;
}

function makeDecl(
  ctx: GenContext,
  prop: TrackedProp,
  source: StyleSourceKind,
  conditional: boolean,
): StyleDeclaration {
  const value =
    prop === 'fontSize'
      ? pick(ctx.rand, FONT_SIZES)
      : prop === 'lineHeight'
        ? pick(ctx.rand, LINE_HEIGHTS)
        : prop === 'color'
          ? pick(ctx.rand, COLORS)
          : pick(ctx.rand, INDENTS);
  const declaration: StyleDeclaration = { prop, value, source, order: ctx.order() };
  if (conditional) {
    declaration.conditionClass = 'is-emph';
  }
  return declaration;
}

function makeNode(
  ctx: GenContext,
  depth: number,
  idPrefix: string,
  source: StyleSourceKind,
): FragmentNode {
  const id = `s${ctx.seq()}`;
  const classList = [`wb-gen`, depth > 0 ? `depth-${depth}` : 'depth-0'];
  const inlineDecls: StyleDeclaration[] = [];
  const props: TrackedProp[] = ['fontSize', 'lineHeight', 'color', 'paddingLeft'];
  for (const prop of props) {
    if (ctx.rand() < 0.55) {
      inlineDecls.push(makeDecl(ctx, prop, source, ctx.rand() < 0.25));
    }
  }
  const children: FragmentNode[] = [];
  if (depth > 0) {
    const childCount = 1 + Math.floor(ctx.rand() * 2);
    for (let i = 0; i < childCount; i += 1) {
      children.push(makeNode(ctx, depth - 1, `${idPrefix}-${i}`, source));
    }
  }
  // 与基准一致：元素可同时包含子元素与文本节点，保证文本节点形态不缩减。
  if (ctx.rand() < 0.6) {
    children.push({
      id: `${id}t`,
      tag: '#text',
      classList: [],
      inlineDecls: [],
      children: [],
      text: `生成节点 ${id} 的文本片段。`,
      origin: source,
      insertIndex: Math.floor(ctx.rand() * 1_000_000),
    });
  }
  return {
    id,
    tag: depth === 0 ? 'p' : 'div',
    classList,
    inlineDecls,
    children,
    origin: source,
    insertIndex: Math.floor(ctx.rand() * 1_000_000),
  };
}

export function buildScale3xFragments(repeat = 3): {
  fragments: Fragment[];
  insertionOrder: string[];
} {
  const rand = mulberry32(20261211);
  let orderValue = 0;
  let seqValue = 0;
  const ctx: GenContext = {
    rand,
    order: () => orderValue++,
    seq: () => seqValue++,
  };

  const fragments: Fragment[] = [];

  for (let batch = 0; batch < repeat; batch += 1) {
    // 每批覆盖全部形态：嵌套、内联、条件、重复类名、空、单文本、内部。
    const nestedSource = LEGAL_SOURCES[batch % 2]!;
    fragments.push({
      fragmentId: `g${batch}-nest`,
      source: nestedSource,
      root: makeNode(ctx, 3, `g${batch}-nest`, nestedSource),
    });

    // 每批第二个深层嵌套片段，保证批次片段数达到基准规模三倍且形态不缩减。
    fragments.push({
      fragmentId: `g${batch}-nest-b`,
      source: LEGAL_SOURCES[(batch + 1) % 2]!,
      root: makeNode(ctx, 2, `g${batch}-nest-b`, LEGAL_SOURCES[(batch + 1) % 2]!),
    });

    const inlineSource = LEGAL_SOURCES[(batch + 1) % 2]!;
    fragments.push({
      fragmentId: `g${batch}-inline`,
      source: inlineSource,
      root: (() => {
        const node = makeNode(ctx, 1, `g${batch}-inline`, inlineSource);
        node.inlineDecls.push(
          makeDecl(ctx, 'fontSize', inlineSource, false),
          makeDecl(ctx, 'color', inlineSource, false),
        );
        return node;
      })(),
    });

    const condSource = LEGAL_SOURCES[batch % 2]!;
    fragments.push({
      fragmentId: `g${batch}-cond`,
      source: condSource,
      root: (() => {
        const node = makeNode(ctx, 1, `g${batch}-cond`, condSource);
        node.classList.push('is-emph');
        node.inlineDecls.push(makeDecl(ctx, 'color', condSource, true));
        return node;
      })(),
    });

    // 重复类名回填：两个来源都使用 wb-dup-gen。
    for (const dupSource of LEGAL_SOURCES) {
      fragments.push({
        fragmentId: `g${batch}-dup-${dupSource.slice(0, 4)}`,
        source: dupSource,
        root: (() => {
          const node = makeNode(ctx, 1, `g${batch}-dup`, dupSource);
          node.classList = ['wb-dup-gen', ...node.classList.slice(1)];
          node.inlineDecls.push(makeDecl(ctx, 'lineHeight', dupSource, false));
          return node;
        })(),
      });
    }

    fragments.push({
      fragmentId: `g${batch}-empty`,
      source: LEGAL_SOURCES[(batch + 1) % 2]!,
      root: {
        id: `s${ctx.seq()}`,
        tag: 'div',
        classList: ['wb-spacer-gen', 'is-empty'],
        inlineDecls: [makeDecl(ctx, 'paddingLeft', LEGAL_SOURCES[(batch + 1) % 2]!, false)],
        children: [],
        origin: LEGAL_SOURCES[(batch + 1) % 2]!,
        insertIndex: Math.floor(rand() * 1_000_000),
      },
    });

    fragments.push({
      fragmentId: `g${batch}-text`,
      source: LEGAL_SOURCES[batch % 2]!,
      root: {
        id: `s${ctx.seq()}`,
        tag: 'p',
        classList: ['wb-plain-gen'],
        inlineDecls: [],
        children: [
          {
            id: `s${ctx.seq()}t`,
            tag: '#text',
            classList: [],
            inlineDecls: [],
            children: [],
            text: `批次 ${batch} 单文本节点片段。`,
            origin: LEGAL_SOURCES[batch % 2]!,
            insertIndex: Math.floor(rand() * 1_000_000),
          },
        ],
        origin: LEGAL_SOURCES[batch % 2]!,
        insertIndex: Math.floor(rand() * 1_000_000),
      },
    });

    fragments.push({
      fragmentId: `g${batch}-internal`,
      source: 'internal-token',
      root: (() => {
        const node = makeNode(ctx, 2, `g${batch}-internal`, 'internal-token');
        node.classList.push('wb-internal-gen', 'debug-trace');
        node.inlineDecls.push(
          {
            prop: 'color',
            value: 'var(--wb-internal-ink-palette)',
            source: 'internal-token',
            order: ctx.order(),
          },
          {
            prop: 'fontSize',
            value: 'var(--wb-debug-force-condensed)',
            source: 'debug-flag',
            order: ctx.order(),
          },
        );
        return node;
      })(),
    });
  }

  // 乱序插入：返回一份被打乱的 fragmentId 顺序，构建侧按此顺序喂入引擎。
  const insertionOrder = fragments.map((fragment) => fragment.fragmentId);
  for (let i = insertionOrder.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rand() * (i + 1));
    [insertionOrder[i], insertionOrder[j]] = [insertionOrder[j]!, insertionOrder[i]!];
  }

  return { fragments, insertionOrder };
}
