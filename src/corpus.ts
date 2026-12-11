import type { MaterialEntry, Section, TextBlock } from "./model";

export const SEARCH_KEYWORDS = [
  "函数",
  "集合",
  "向量",
  "导数",
  "积分",
  "概率",
  "平行",
  "三角形",
  "方程",
  "极限",
  "矩阵",
  "圆周率",
  "分数",
  "公式",
  "定理",
  "样本",
  "距离",
  "面积",
  "曲线",
  "坐标",
] as const;

const GENERIC_SENTENCES = [
  "先观察对象的结构，再逐步写出条件与结论。",
  "把已知量、未知量和约束条件分别列出，可以降低推理负担。",
  "在同一页内比较两种表示法，有助于发现不变量。",
  "完成推导后，应回到图形或数据中检查结果是否合理。",
  "书写过程要保留关键步骤，并在必要时补充单位。",
  "遇到复杂情形时，可以先研究一个更小的特例。",
  "把结论改写成可检验的命题，能够减少表述歧义。",
  "图形、符号与文字三种表达之间应保持含义一致。",
  "注意题目中的范围限制，避免在变形时扩大定义域。",
  "若两种算法得到相同结果，可用它们相互校验。",
];

const TOPIC_SENTENCES = (topic: string): string[] => [
  `${topic}是本节的核心对象，理解它的定义是后续推理的起点。`,
  `讨论${topic}时，要同时关注代数表达与几何直观。`,
  `教材先用一个具体例子说明${topic}，再把它推广到一般情形。`,
  `${topic}的相关结论需要满足题目给出的前提条件。`,
  `复习时可以把${topic}与已经学过的知识建立联系。`,
];

const FORMULAS = [
  "f(x)=x²+1",
  "a²+b²=c²",
  "A∩B={x|x∈A且x∈B}",
  "S=πr²",
  "lim(x→0)sin(x)/x=1",
  "P(A|B)=P(A∩B)/P(B)",
  "∑(i=1..n)i=n(n+1)/2",
  "y=ax+b",
  "|AB|=√((x₂-x₁)²+(y₂-y₁)²)",
  "C(n,k)=n!/(k!(n-k)!)",
];

function block(
  id: string,
  text: string,
  role: TextBlock["role"] = "paragraph",
  label = "正文",
): TextBlock {
  return { id, text, role, label, start: 0, end: 0 };
}

function paragraph(prefix: string, index: number, text: string): Section {
  return {
    kind: "paragraph",
    block: block(`${prefix}-p${index}`, text, "paragraph", `正文第 ${index} 段`),
  };
}

function formula(prefix: string, text: string): Section {
  return {
    kind: "formula",
    block: block(`${prefix}-f`, text, "formula", "公式片段"),
  };
}

function closedFold(prefix: string, topic: string): Section {
  return {
    kind: "fold",
    id: `${prefix}-fold`,
    title: "折叠拓展",
    summary: block(
      `${prefix}-fold-summary`,
      "拓展阅读：点击展开",
      "summary",
      "折叠面板标题",
    ),
    body: [
      block(
        `${prefix}-fold-body`,
        `在折叠面板内，${topic}的例子需要展开后才能看到。`,
        "paragraph",
        "折叠面板正文",
      ),
    ],
    open: false,
  };
}

function openFold(prefix: string, topic: string): Section {
  return {
    kind: "fold",
    id: `${prefix}-fold`,
    title: "已展开提示",
    summary: block(
      `${prefix}-fold-summary`,
      "可见的子栏目",
      "summary",
      "折叠面板标题",
    ),
    body: [
      block(
        `${prefix}-fold-body`,
        `这里已展开，${topic}的说明与例题均处于可见状态。`,
        "paragraph",
        "已展开面板正文",
      ),
    ],
    open: true,
  };
}

function occluded(prefix: string, topic: string): Section {
  return {
    kind: "occluded",
    id: `${prefix}-cover`,
    title: "浮层遮挡区",
    body: [
      block(
        `${prefix}-covered`,
        `${topic}的这条说明被装饰浮层覆盖，正文实际上无法阅读。`,
        "paragraph",
        "浮层遮挡正文",
      ),
    ],
  };
}

function suppressed(
  prefix: string,
  topic: string,
  hiddenStyle: "opacity" | "visibility" | "clip",
): Section {
  return {
    kind: "suppressed",
    id: `${prefix}-suppressed`,
    title: "样式隐藏片段",
    hiddenStyle,
    block: block(
      `${prefix}-hidden-${hiddenStyle}`,
      `${topic}的这段内容被样式隐藏，虽然仍在文档中，但屏幕上不可见。`,
      "paragraph",
      `样式隐藏（${hiddenStyle}）`,
    ),
  };
}

function genericSentence(index: number): string {
  return GENERIC_SENTENCES[index % GENERIC_SENTENCES.length] as string;
}

function topicSentence(topic: string, index: number): string {
  const sentences = TOPIC_SENTENCES(topic);
  return sentences[index % sentences.length] as string;
}

function makeSections(
  variant: number,
  topic: string,
  index: number,
): Section[] {
  const prefix = `e${index}`;
  const p1 = paragraph(prefix, 1, genericSentence(index));
  const p2 = paragraph(
    prefix,
    2,
    `${genericSentence(index + 3)}${topicSentence(topic, index)}`,
  );
  const p3 = paragraph(prefix, 3, genericSentence(index + 7));
  const f = formula(prefix, FORMULAS[index % FORMULAS.length] as string);

  switch (variant) {
    case 0:
      return [
        p1,
        paragraph(prefix, 4, topicSentence(topic, index + 1)),
        f,
        p3,
      ];
    case 1:
      return [p1, closedFold(prefix, topic), p3];
    case 2:
      return [p1, occluded(prefix, topic), p3];
    case 3:
      return [p1, suppressed(prefix, topic, "opacity"), p3];
    case 4:
      return [p1, p2, paragraph(prefix, 5, topicSentence(topic, index + 2)), f];
    case 5:
      return [
        paragraph(prefix, 6, topicSentence(topic, index)),
        closedFold(prefix, topic),
        p3,
      ];
    case 6:
      return [
        paragraph(prefix, 7, topicSentence(topic, index + 3)),
        occluded(prefix, topic),
        f,
      ];
    case 7:
      return [p1, suppressed(prefix, topic, "visibility"), p3];
    case 8:
      return [
        p1,
        openFold(prefix, topic),
        paragraph(prefix, 8, `${topicSentence(topic, index + 4)}${genericSentence(index + 1)}`),
        f,
      ];
    case 9:
      return [p1, suppressed(prefix, topic, "clip"), p3];
    case 10:
      return [p1, p2, p3, f];
    case 11:
      return [
        p1,
        closedFold(prefix, topic),
        paragraph(prefix, 9, `结论中再次出现${topic}，用于核对可见与折叠内容的差异。`),
        f,
      ];
    default:
      return [p1, p2, p3];
  }
}

function flattenSectionText(sections: Section[]): string {
  const parts: string[] = [];
  for (const section of sections) {
    switch (section.kind) {
      case "paragraph":
      case "formula":
        parts.push(section.block.text);
        break;
      case "fold":
        parts.push(section.summary.text);
        for (const item of section.body) parts.push(item.text);
        break;
      case "occluded":
        for (const item of section.body) parts.push(item.text);
        break;
      case "suppressed":
        parts.push(section.block.text);
        break;
    }
  }
  return parts.join("");
}

function assignOffsets(sections: Section[]): void {
  let cursor = 0;
  const visit = (item: TextBlock): void => {
    item.start = cursor;
    item.end = cursor + item.text.length;
    cursor = item.end;
  };
  for (const section of sections) {
    switch (section.kind) {
      case "paragraph":
      case "formula":
        visit(section.block);
        break;
      case "fold":
        visit(section.summary);
        for (const item of section.body) visit(item);
        break;
      case "occluded":
        for (const item of section.body) visit(item);
        break;
      case "suppressed":
        visit(section.block);
        break;
    }
  }
}

function longEntry(index: number, topic: string): MaterialEntry {
  const chunks: string[] = [];
  for (let i = 0; i < 38; i += 1) {
    const marker =
      i === 0
        ? `${topic}的完整推导需要从基本定义开始。`
        : i === 19
          ? `中间检查点：再次确认${topic}的定义域与值域。`
          : i === 37
            ? `末段结论：${topic}的条件必须与图形范围一致。`
            : genericSentence(index + i);
    chunks.push(marker);
  }
  const sections: Section[] = [
    paragraph(`e${index}`, 1, chunks.join("")),
  ];
  assignOffsets(sections);
  const sourceId = `M-${String(index + 1).padStart(4, "0")}`;
  return {
    key: `${sourceId}@r1`,
    sourceId,
    revision: 1,
    title: `长条目 · ${topic}综合推导`,
    topic,
    text: flattenSectionText(sections),
    sections,
    edgeCase: "long",
  };
}

export function createCorpus(scale: 1 | 3 = 1): {
  version: string;
  scale: 1 | 3;
  keywords: string[];
  entries: MaterialEntry[];
} {
  const entries: MaterialEntry[] = [];
  const count = 120 * scale;
  let duplicateSource = "";

  for (let index = 0; index < count; index += 1) {
    if (index === 17) {
      const topic = SEARCH_KEYWORDS[17 % SEARCH_KEYWORDS.length] as string;
      const entry = longEntry(index, topic);
      entries.push(entry);
      continue;
    }

    const topic = SEARCH_KEYWORDS[index % SEARCH_KEYWORDS.length] as string;
    // Shift the structural variant by topic block so every recurring
    // keyword encounters visible and concealed carrying contexts.
    const variant = (index + Math.floor(index / 20)) % 12;
    const sourceId =
      index === 23
        ? duplicateSource
        : `M-${String(index + 1).padStart(4, "0")}`;
    if (index === 22) duplicateSource = sourceId;

    let sections: Section[];
    let edgeCase: MaterialEntry["edgeCase"];
    if (index === 7) {
      sections = [];
      edgeCase = "empty";
    } else if (index === 11) {
      sections = [
        {
          kind: "formula",
          block: block(`e${index}-single`, "π", "formula", "单字符公式"),
        },
      ];
      edgeCase = "single-formula";
    } else {
      sections = makeSections(variant, topic, index);
      if (index === 23) edgeCase = "duplicate-id";
    }

    assignOffsets(sections);
    entries.push({
      key: `${sourceId}@r${index === 23 ? 2 : 1}`,
      sourceId,
      revision: index === 23 ? 2 : 1,
      title: `第 ${String(index + 1).padStart(3, "0")} 课 · ${topic}`,
      topic,
      text: flattenSectionText(sections),
      sections,
      edgeCase,
    });
  }

  return {
    version: `math-corpus-v1-${count}`,
    scale,
    keywords: [...SEARCH_KEYWORDS],
    entries,
  };
}
