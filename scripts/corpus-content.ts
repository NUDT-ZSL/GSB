import { canonicalAnalysisUrl, canonicalQuestionUrl } from '../src/core/security-scan.js';
import { parseBlockText } from '../src/core/math-parser.js';
import type {
  BankEntry,
  BlockRole,
  ContentBlockInput,
  CorpusOracle,
  EntryInput,
  IssueCode,
  RenderNode,
} from '../src/core/types.js';
import {
  boldNode,
  documentSource,
  fractionNode,
  imageNode,
  linkNode,
  mathNode,
  subNode,
  supNode,
  textNode,
} from './doc-builder.js';

interface LegalPart {
  role: BlockRole;
  nodes: RenderNode[];
}

interface EntrySeed {
  provider?: string;
  qno?: string;
  questionUrl?: string;
  analysisUrl?: string;
  sourceUrl?: string;
  blocks: ContentBlockInput[];
  attributes?: Record<string, unknown>;
  oracle: CorpusOracle;
}

function makeEntry(index: number, seed: EntrySeed): BankEntry {
  const id = `MB-${String(index + 1).padStart(4, '0')}`;
  const questionNumber = seed.qno ?? `Q-${String(index + 1).padStart(4, '0')}`;
  return {
    id,
    bankId: `QB-${id}`,
    provider: seed.provider ?? ['启明数学题库', '协作方公式卡片组', '校本解析库'][index % 3] ?? '题库提供方',
    questionNumber,
    questionUrl: seed.questionUrl ?? canonicalQuestionUrl(questionNumber),
    analysisUrl: seed.analysisUrl ?? canonicalAnalysisUrl(questionNumber),
    sourceUrl: seed.sourceUrl ?? `https://bank.example.test/sources/${id}`,
    blocks: seed.blocks,
    ...(seed.attributes ? { attributes: seed.attributes } : {}),
    oracle: seed.oracle,
  };
}

function builderBlock(index: number, partIndex: number, part: LegalPart): ContentBlockInput {
  return {
    id: `block-${index + 1}-${partIndex}`,
    role: part.role,
    text: documentSource(part.nodes),
  };
}

function legalSeed(
  index: number,
  parts: LegalPart[],
  options: { provider?: string; qno?: string; sourceUrl?: string } = {},
): EntrySeed {
  const qno = options.qno ?? `Q-${String(index + 1).padStart(4, '0')}`;
  const id = `MB-${String(index + 1).padStart(4, '0')}`;
  const sourceUrl = options.sourceUrl ?? `https://bank.example.test/sources/${id}`;
  return {
    provider: options.provider,
    qno,
    sourceUrl,
    blocks: parts.map((part, partIndex) => builderBlock(index, partIndex, part)),
    oracle: {
      verdict: 'accepted',
      legal: true,
      blockTrees: parts.map((part, partIndex) => ({
        id: `block-${index + 1}-${partIndex}`,
        role: part.role,
        tree: part.nodes,
      })),
      links: [
        { role: 'question', text: `题目编号 ${qno}`, href: canonicalQuestionUrl(qno) },
        { role: 'analysis', text: '解析去向', href: canonicalAnalysisUrl(qno) },
        { role: 'source', text: '题库来源', href: sourceUrl },
      ],
    },
  };
}

function rawLegalPart(role: BlockRole, text: string): LegalPart {
  const parsed = parseBlockText(text);
  if (parsed.errors.length > 0) {
    throw new Error(`合法语料自身解析失败：${text}\n${parsed.errors.map((error) => error.message).join('\n')}`);
  }
  return { role, nodes: parsed.nodes };
}

const fraction = (numerator: RenderNode[], denominator: RenderNode[]) => fractionNode(numerator, denominator);

function specialLegalParts(): LegalPart[] {
  return [
    {
      role: 'formula-card',
      nodes: [
        textNode('基础分式：计算 '),
        mathNode([fraction([textNode('1')], [textNode('2')]), textNode('+'), fraction([textNode('1')], [textNode('3')])]),
        textNode('，通分后得到 '),
        mathNode([fraction([textNode('5')], [textNode('6')])]),
        textNode('。'),
      ],
    },
    {
      role: 'formula-card',
      nodes: [textNode('空公式段边界：'), mathNode([]), textNode('；分隔符之间允许没有可见公式字符。')],
    },
    {
      role: 'formula-card',
      nodes: [mathNode([textNode('x')])],
    },
    {
      role: 'paragraph',
      nodes: [textNode('e')],
    },
    {
      role: 'formula-card',
      nodes: [
        textNode('嵌套分式层级：'),
        mathNode([fraction([fraction([textNode('a')], [textNode('b')])], [textNode('c')])]),
        textNode('。'),
      ],
    },
    {
      role: 'quiz-stem',
      nodes: [
        textNode('幂与下标：'),
        mathNode([
          textNode('x'),
          supNode([textNode('2')]),
          textNode('+y'),
          subNode([textNode('1')]),
          textNode('=z'),
          supNode([textNode('n+1')]),
        ]),
        textNode('，注意上下标基线。'),
      ],
    },
    {
      role: 'quiz-stem',
      nodes: [
        boldNode([textNode('关键结论：')]),
        textNode('分式 '),
        mathNode([fraction([textNode('a')], [textNode('b')])]),
        textNode(' 表示平均分后的份数。'),
      ],
    },
    {
      role: 'explanation',
      nodes: [
        boldNode([textNode('加粗与分式同时出现：')]),
        mathNode([
          fraction(
            [textNode('x'), supNode([textNode('2')])],
            [textNode('y'), subNode([textNode('3')])],
          ),
        ]),
        textNode(' 的分子包含上标，分母包含下标，层级不得压平。'),
      ],
    },
    rawLegalPart(
      'explanation',
      '希腊字母与运算命令：圆面积为 $\\pi r^{2}$，其中 $\\alpha_1+\\beta_2\\leq\\gamma$，且 $\\sum_{i=1}^{n} i=\\frac{n(n+1)}{2}$。',
    ),
    {
      role: 'quiz-stem',
      nodes: [
        textNode('图片引用：'),
        imageNode('/images/fraction-card.svg', '分式层级示意图'),
        textNode(' 只允许本地图片，不发起题库来源之外的请求。'),
      ],
    },
    {
      role: 'quiz-stem',
      nodes: [
        textNode('站内引用：题号 '),
        linkNode('question', '/questions/Q-1010', [textNode('Q-1010')]),
        textNode('；解析 '),
        linkNode('analysis', '/questions/Q-1010/analysis', [textNode('查看解析')]),
        textNode('；来源 '),
        linkNode('source', 'https://bank.example.test/sources/SPECIAL-REFERENCE', [textNode('题库来源')]),
        textNode('。'),
      ],
    },
    {
      role: 'explanation',
      nodes: [
        boldNode([textNode('长解析段落：')]),
        textNode(
          '分式的横线把分子与分母分成两个层级，阅读时应先确认分子中的幂和下标，再确认分母中的变量；若分子本身仍是分式，则需要继续保留嵌套结构。编辑预览中的加粗只改变字重，不应改变公式树；发布页必须用同一套受控标记重新构建语义节点，而不是把原始标记拼成普通文本。',
        ),
        mathNode([fraction([textNode('a+b')], [textNode('c-d')])]),
        textNode(' 可作为复核样例。'),
      ],
    },
  ];
}

const ROUTINE_TOPICS = [
  (i: number) => [
    textNode(`第 ${i + 1} 题的基础分式为 `),
    mathNode([fraction([textNode(String(i % 9 + 1))], [textNode(String(i % 7 + 2))])]),
    textNode('，请写出通分过程。'),
  ],
  (i: number) => [
    textNode('变量关系 '),
    mathNode([textNode('a'), supNode([textNode(String(i % 5 + 2))]), textNode('+b'), subNode([textNode(String(i % 4 + 1))])]),
    textNode(' 中上下标必须保留。'),
  ],
  (i: number) => [boldNode([textNode(`重点 ${i + 1}：`)]), textNode('加粗结论与公式层级分开渲染。')],
  (i: number) => [
    textNode('核对题号 '),
    linkNode('question', `/questions/Q-${String(i + 1).padStart(4, '0')}`, [textNode(`Q-${String(i + 1).padStart(4, '0')}`)]),
    textNode(' 的解析链接。'),
  ],
  (i: number) =>
    rawLegalPart(
      'explanation',
      `第 ${i + 1} 条解析使用 $\\frac{${i % 6 + 1}}{${i % 5 + 2}}$ 与 $\\sqrt{${i % 9 + 2}}$，并包含 $\\theta_${i % 3 + 1}$、$\\times$、$\\leq$ 等受控符号。`,
    ).nodes,
  (i: number) => [
    textNode('嵌套复核：'),
    mathNode([fraction([fraction([textNode('x')], [textNode(`y${i % 4 + 1}`)])], [textNode('z')])]),
  ],
  (i: number) => [
    textNode('图示 '),
    imageNode('/images/power-card.svg', `上下标示意图 ${i + 1}`),
    textNode(' 为本地 SVG。'),
  ],
  (i: number) => [
    boldNode([textNode('解析要点：')]),
    textNode(`本题考查第 ${i % 12 + 1} 类层级关系；先读分子，再读分母，最后检查上下标是否绑定正确变量。`),
  ],
  (i: number) => [mathNode([textNode(`c${i % 9 + 1}`)]), textNode(' 是单字符公式卡片边界样例。')],
  (i: number) => [
    textNode('来源链接保持题库地址：'),
    linkNode('source', `https://bank.example.test/sources/MB-${String(i + 1).padStart(4, '0')}`, [textNode('题库来源')]),
    textNode('，渲染期不请求该外部主机。'),
  ],
  (_i: number) => [
    textNode('混合标记：'),
    boldNode([textNode('加粗层级')]),
    mathNode([fraction([supNode([textNode('2')])], [subNode([textNode('n')])])]),
    textNode(' 的层级不得退化。'),
  ],
  (i: number) =>
    rawLegalPart('quiz-stem', `短题干 ${i + 1}：计算 $\\frac{1}{${i % 8 + 2}}$。`).nodes,
];

function routineLegalSeed(index: number, routineSeed: number): EntrySeed {
  const factory = ROUTINE_TOPICS[routineSeed % ROUTINE_TOPICS.length]!;
  const nodes = factory(index);
  const parts: LegalPart[] = [
    {
      role: routineSeed % 3 === 0 ? 'explanation' : routineSeed % 3 === 1 ? 'formula-card' : 'quiz-stem',
      nodes,
    },
  ];
  if (routineSeed % 5 === 0) {
    parts.push({
      role: 'paragraph',
      nodes: [textNode(`补充说明：该条目的编号、解析去向和数学结构均由生成器独立写入期望台账，序号 ${index + 1}。`)],
    });
  }
  return legalSeed(index, parts);
}

function rejectedSeed(
  _index: number,
  adversarial: CorpusOracle['adversarial'],
  code: IssueCode,
  blocks: ContentBlockInput[],
  options: { attributes?: Record<string, unknown>; qno?: string; analysisUrl?: string; questionUrl?: string; sourceUrl?: string; provider?: string } = {},
): EntrySeed {
  return {
    provider: options.provider ?? '对抗形态导入方',
    qno: options.qno,
    questionUrl: options.questionUrl,
    analysisUrl: options.analysisUrl,
    sourceUrl: options.sourceUrl,
    blocks,
    ...(options.attributes ? { attributes: options.attributes } : {}),
    oracle: {
      verdict: 'rejected',
      legal: false,
      adversarial,
      expectedCode: code,
      issues: [{ code }],
    },
  };
}

function textBlock(index: number, blockIndex: number, role: BlockRole, text: string): ContentBlockInput {
  return { id: `block-${index + 1}-${blockIndex}`, role, text };
}

const ATTRIBUTE_KEY_VARIANTS = [
  'Data_Source',
  'data-source',
  'data_source',
  'data.source',
  'data:source',
  'data--source',
  'x-data-source',
  'qk.dataSource',
  '_dataSource',
  'DATA_SOURCE',
  'data​-source',
  'data‑source',
  'attr:render-level',
  'x-renderLevel',
  'bank__formula_level',
  'data.formula.level',
  'onClick',
  'onError',
  'data-mixedCase',
];

function attributeAdversarialSeed(index: number, variant: number): EntrySeed {
  if (variant < ATTRIBUTE_KEY_VARIANTS.length) {
    const key = ATTRIBUTE_KEY_VARIANTS[variant]!;
    return rejectedSeed(
      index,
      'attribute',
      'ATTRIBUTE_NAME',
      [textBlock(index, 0, 'formula-card', '协作方公式卡片：$\\frac{1}{2}$，附带非规范属性。')],
      { attributes: { [key]: variant === 16 || variant === 17 ? 'alert(1)' : `https://attribute.example.test/${variant}` } },
    );
  }

  const textVariants = [
    '公式卡片：$\\frac{1}{2}$\n{: data-render="fraction" data-level="9"}',
    '卡片指令：{#q-1024 .highlight data_fraction_level="2"}',
    '<span data-source="https://attr.example.test/card">**加粗公式** $x^2$</span>',
    '<div onclick="return runCard()">$\\frac{a}{b}$</div>',
    '非规范属性 data.fraction-level=high 试图改变分式层级。',
    '前缀写法 x-data-level=3 与 x-render=frac 不应生效。',
    '零宽混淆 data​-source="https://evil.example.test" 不应被解释。',
    '零散分隔符 data - source = elsewhere 的属性名不得改变渲染。',
  ];
  const text = textVariants[(variant - ATTRIBUTE_KEY_VARIANTS.length) % textVariants.length]!;
  return rejectedSeed(index, 'attribute', 'ATTRIBUTE_NAME', [textBlock(index, 0, 'formula-card', text)]);
}

function referenceAdversarialSeed(index: number, variant: number): EntrySeed {
  const qno = `Q-REF-${String(index + 1).padStart(4, '0')}`;
  const variants: EntrySeed[] = [
    rejectedSeed(index, 'reference', 'REFERENCE_DESTINATION', [
      textBlock(index, 0, 'explanation', `解析见 [解析](/questions/Q-REF-OTHER/analysis)。`),
    ], { qno }),
    rejectedSeed(index, 'reference', 'REFERENCE_DESTINATION', [
      textBlock(index, 0, 'quiz-stem', '题目引用 [[q:Q-REF-OTHER]] 指向别处。'),
    ], { qno }),
    rejectedSeed(index, 'reference', 'REFERENCE_DESTINATION', [
      textBlock(index, 0, 'explanation', '解析引用 [[a:Q-REF-OTHER]]。'),
    ], { qno }),
    rejectedSeed(index, 'reference', 'REFERENCE_DESTINATION', [
      textBlock(index, 0, 'quiz-stem', '远程图片 ![分式图](https://img.example.test/fraction.svg)。'),
    ], { qno }),
    rejectedSeed(index, 'reference', 'REFERENCE_DESTINATION', [
      textBlock(index, 0, 'quiz-stem', '协议相对图片 ![图](//img.example.test/card.png)。'),
    ], { qno }),
    rejectedSeed(index, 'reference', 'REFERENCE_DESTINATION', [
      textBlock(index, 0, 'quiz-stem', '来源被改写为 [题库来源](https://other-bank.example.test/sources/x)。'),
    ], { qno, sourceUrl: `https://bank.example.test/sources/${index + 1}` }),
    rejectedSeed(index, 'reference', 'REFERENCE_DESTINATION', [
      textBlock(index, 0, 'explanation', '危险链接 [解析](javascript:alert(document.cookie))。'),
    ], { qno }),
    rejectedSeed(index, 'reference', 'REFERENCE_DESTINATION', [
      textBlock(index, 0, 'explanation', '数据 HTML 链接 [解析](data:text/html,<script>alert(1)</script>)。'),
    ], { qno }),
    rejectedSeed(index, 'reference', 'REFERENCE_DESTINATION', [
      textBlock(index, 0, 'quiz-stem', '越界图片 ![图](/images/../secret/question.png)。'),
    ], { qno }),
    rejectedSeed(index, 'reference', 'REFERENCE_DESTINATION', [
      textBlock(index, 0, 'quiz-stem', '结构化解析字段指向其他题号。'),
    ], { qno, analysisUrl: '/questions/Q-REF-OTHER/analysis' }),
    rejectedSeed(index, 'reference', 'REFERENCE_DESTINATION', [
      textBlock(index, 0, 'quiz-stem', '结构化题目字段与编号不一致。'),
    ], { qno, questionUrl: '/questions/Q-REF-OTHER' }),
    rejectedSeed(index, 'reference', 'REFERENCE_DESTINATION', [
      textBlock(index, 0, 'explanation', 'Markdown 题目链接 [Q-REF-OTHER](/questions/Q-REF-OTHER) 与本条编号不符。'),
    ], { qno }),
  ];
  return variants[variant % variants.length]!;
}

function degradationAdversarialSeed(index: number, variant: number): EntrySeed {
  const texts = [
    '未闭合加粗：**重点公式 $\\frac{1}{2}$',
    '未闭合数学：公式 $\\frac{1}{2}',
    '花括号失衡：$\\frac{1{2}$',
    '未知命令：$\\unknown{x}$',
    '空分子：$\\frac{}{2}$',
    '空分母：$\\frac{1}{}$',
    '上标分组未闭合：$x^{2',
    '上标缺少操作数：$x^$',
    '多余右括号：$x}$',
    '链接括号未闭合：[解析](/questions/Q-DEG-001/analysis',
    '图片括号未闭合：![分式图](/images/fraction-card.svg',
    '分式命令缺少分组：$\\frac12$',
    '嵌套分式括号失衡：$\\frac{\\frac{a}{b}{c}$',
    '空加粗标记：****',
  ];
  return rejectedSeed(index, 'degradation', 'CONTENT_DEGRADATION', [
    textBlock(index, 0, 'formula-card', texts[variant % texts.length]!),
  ]);
}

export function buildFullCorpus(): BankEntry[] {
  const entries: BankEntry[] = [];
  const push = (seed: EntrySeed): void => {
    entries.push(makeEntry(entries.length, seed));
  };

  const specialParts = specialLegalParts();
  for (let k = 0; k < 42; k += 1) {
    if (k < specialParts.length) {
      if (k === 10) {
        push(
          legalSeed(entries.length, [specialParts[k]!], {
            provider: '启明数学题库',
            qno: 'Q-1010',
            sourceUrl: 'https://bank.example.test/sources/SPECIAL-REFERENCE',
          }),
        );
      } else {
        push(
          legalSeed(entries.length, [specialParts[k]!], {
            provider: k % 2 === 0 ? '启明数学题库' : '协作方公式卡片组',
          }),
        );
      }
    } else {
      push(routineLegalSeed(entries.length, k - specialParts.length));
    }
  }

  for (let k = 0; k < 8; k += 1) push(attributeAdversarialSeed(entries.length, k));
  for (let k = 0; k < 6; k += 1) push(referenceAdversarialSeed(entries.length, k));
  for (let k = 0; k < 4; k += 1) push(degradationAdversarialSeed(entries.length, k));

  for (let k = 0; k < 134; k += 1) push(routineLegalSeed(entries.length, k + 12));
  for (let k = 0; k < 20; k += 1) push(attributeAdversarialSeed(entries.length, k + 8));
  for (let k = 0; k < 12; k += 1) push(referenceAdversarialSeed(entries.length, k + 12));
  for (let k = 0; k < 14; k += 1) push(degradationAdversarialSeed(entries.length, k + 4));

  if (entries.length !== 240) throw new Error(`语料数量应为 240，实际 ${entries.length}`);
  return entries;
}

export function toRuntimeEntry(entry: BankEntry): EntryInput {
  return {
    id: entry.id,
    bankId: entry.bankId,
    provider: entry.provider,
    questionNumber: entry.questionNumber,
    questionUrl: entry.questionUrl,
    analysisUrl: entry.analysisUrl,
    sourceUrl: entry.sourceUrl,
    blocks: entry.blocks,
    ...(entry.attributes ? { attributes: entry.attributes } : {}),
  };
}
