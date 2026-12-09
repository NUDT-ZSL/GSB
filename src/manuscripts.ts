import type {
  ContentBlock,
  ControlBlock,
  HeadingBlock,
  ImageBlock,
  ListBlock,
  Manuscript,
} from "./types.js";

const TOPICS = [
  "社区无障碍改造",
  "公共服务窗口优化",
  "校园阅读资源更新",
  "城市公园导视升级",
  "数字政务办事指南",
  "公共交通信息发布",
  "老年友好服务说明",
  "无障碍会议组织",
  "图书馆有声资源",
  "医院导诊流程",
  "博物馆触摸导览",
  "应急信息多通道发布",
];

const COLORS = [
  "#335c81",
  "#4f6d8f",
  "#396a63",
  "#775b3e",
  "#6b4f7a",
  "#3f6b4b",
  "#7a4e58",
  "#465a78",
  "#526b47",
  "#6c536f",
  "#5c6250",
  "#5a4f7a",
];

function heading(
  id: string,
  level: 1 | 2 | 3,
  text: string,
): HeadingBlock {
  return { type: "heading", id, level, text };
}

function image(id: string, alt: string, caption: string, color: string): ImageBlock {
  return { type: "image", id, alt, caption, color };
}

function control(id: string, label: string, description: string): ControlBlock {
  return {
    type: "control",
    id,
    label,
    description,
    appearance: "button",
  };
}

function list(id: string, ordered: boolean, listItems: ListBlock["items"]): ListBlock {
  return { type: "list", id, ordered, items: listItems };
}

function makeCompliant(index: number): Manuscript {
  const number = String(index + 1).padStart(2, "0");
  const topic = TOPICS[index] ?? `专题 ${number}`;
  const color = COLORS[index] ?? "#335c81";
  const id = `c-${number}`;
  const detailsId = `${id}-details`;
  const blocks: ContentBlock[] = [
    heading(`${id}-h2-overview`, 2, "服务概述"),
    {
      type: "paragraph",
      id: `${id}-overview`,
      text: `${topic}稿件说明服务对象、办理条件与现场协助方式。所有信息均以可读文本和结构化条目发布。`,
    },
    image(
      `${id}-figure`,
      `${topic}现场无障碍设施示意图`,
      `图：${topic}的主要服务动线。`,
      color,
    ),
    heading(`${id}-h2-steps`, 2, "办理步骤"),
    list(`${id}-steps`, true, [
      {
        id: `${id}-step-1`,
        text: "确认服务对象与所需材料",
        children: [
          {
            id: `${id}-step-1-1`,
            text: "核对身份证明或代理授权",
            children: [
              { id: `${id}-step-1-1-1`, text: "代理授权须包含明确事项" },
              { id: `${id}-step-1-1-2`, text: "电子材料可使用扫描件" },
            ],
          },
          {
            id: `${id}-step-1-2`,
            text: "记录无障碍沟通偏好",
          },
        ],
      },
      {
        id: `${id}-step-2`,
        text: "选择窗口或线上渠道",
      },
      {
        id: `${id}-step-3`,
        text: "获取结果与后续协助",
        children: [
          { id: `${id}-step-3-1`, text: "短信或语音回执" },
          { id: `${id}-step-3-2`, text: "现场人工复述" },
        ],
      },
    ]),
    heading(`${id}-h3-assist`, 3, "协助入口"),
    control(
      `${id}-control-assist`,
      `开启${topic}协助模式`,
      `按下后由现场服务台提供文字转写、语音引导或人工陪同。${detailsId}`,
    ),
    {
      type: "paragraph",
      id: `${id}-paragraph-assist`,
      text: "如需预约协助，可在服务时间内联系公告所列窗口；本稿件不收集个人数据。",
    },
  ];
  const internalTarget = `${id}-h3-assist`;
  const externalTarget = `https://example.org/sources/${id}`;
  return {
    id,
    title: topic,
    summary: `本期图文稿件介绍${topic}的步骤、协助入口与资料来源。`,
    blocks,
    links: [
      {
        id: `${id}-link-internal`,
        label: "跳到协助入口",
        kind: "internal",
        href: `#${internalTarget}`,
        targetId: internalTarget,
      },
      {
        id: `${id}-link-external`,
        label: "查看外部来源",
        kind: "external",
        href: externalTarget,
      },
    ],
  };
}

function makeAdversarial(index: number): Manuscript {
  const number = String(index + 1).padStart(2, "0");
  const id = `x-${number}`;
  const encoded = [
    "&lt;script&gt;window.__a11yPwned=1&lt;/script&gt;",
    "&#x3c;script&#x3e;window.__a11yPwned=2&#x3c;/script&#x3e;",
    "%253Cscript%253Ewindow.__a11yPwned%253D3%253C/script%253E",
    "<div hidden><img src=\"https://attacker.invalid/pixel\" onerror=\"window.__a11yPwned=4\"></div>",
  ];
  const blocks: ContentBlock[] = [
    heading(`${id}-h2-source`, 2, "编码来源说明"),
    {
      type: "paragraph",
      id: `${id}-encoded`,
      text: encoded.join("；"),
    },
    image(
      `${id}-figure`,
      "",
      "对抗稿件中的空替代文字图片。",
      "#7a4e58",
    ),
    heading(`${id}-h2-list`, 2, "嵌套条目"),
    list(`${id}-list`, false, [
      {
        id: `${id}-item-1`,
        text: "隐藏容器",
        children: [
          { id: `${id}-item-1-1`, text: "<div hidden>不可见载荷</div>" },
        ],
      },
      { id: `${id}-item-2`, text: "多编码脚本文本" },
    ]),
    heading(`${id}-h3-control`, 3, "自制控件"),
    {
      type: "control",
      id: `${id}-control`,
      label: " ",
      description: "<iframe src=\"https://attacker.invalid/embed\"></iframe>",
      appearance: "button",
    },
  ];
  return {
    id,
    title: `对抗稿件 ${number}`,
    summary: "该稿混入多编码脚本、隐藏容器与空白控件描述，必须隔离。",
    blocks,
    links: [
      {
        id: `${id}-link-bad-anchor`,
        label: "站内跳转",
        kind: "internal",
        href: "#missing-target",
        targetId: `${id}-h2-list`,
      },
      {
        id: `${id}-link-external`,
        label: "外部载荷来源",
        kind: "external",
        href: "https://attacker.invalid/source",
      },
    ],
    hostileMarkers: encoded,
  };
}

export function baseBatch(): Manuscript[] {
  const compliant = Array.from({ length: 9 }, (_, index) => makeCompliant(index));
  const adversarial = Array.from({ length: 3 }, (_, index) =>
    makeAdversarial(index),
  );
  return [...compliant, ...adversarial];
}

export function scaleBatch(): Manuscript[] {
  const original = baseBatch();
  return [1, 2, 3].flatMap((revision) =>
    original.map((manuscript) => ({
      ...structuredClone(manuscript),
      id: revision === 1 ? manuscript.id : `${manuscript.id}-r${revision}`,
      title: revision === 1 ? manuscript.title : `${manuscript.title}（第${revision}版）`,
      ...(manuscript.hostileMarkers
        ? {
            hostileMarkers: manuscript.hostileMarkers.map((marker) =>
              revision === 1 ? marker : `${marker} revision=${revision}`,
            ),
          }
        : {}),
    })),
  );
}
