import { mkdir, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import type {
  FragmentAnchor,
  IssueCategory,
  PosterFragment,
  ReferenceDecision,
  ReferenceIssue,
  TextBlock,
} from "../src/types.js";
import { compareStrings, fileManifest } from "../src/util.js";

const ROOT = process.cwd();
const CORPUS_DIR = resolve(ROOT, "corpus");
const REFERENCE_DIR = resolve(ROOT, "reference");

interface OracleFault {
  category: IssueCategory;
  location: string;
}

interface GeneratedItem {
  fragment: PosterFragment;
  faults: OracleFault[];
}

const TITLE_STEMS = [
  "海藻多糖微结构",
  "海岸沉积物碳通量",
  "近岸气溶胶迁移",
  "珊瑚共生菌群",
  "盐沼湿地氮循环",
  "深海热液矿物",
  "城市热岛剖面",
  "极地冰芯记录",
  "流域微塑料",
  "红树林蓝碳",
  "贝类附着机制",
  "潮间带光谱",
];

const PALETTES = [
  ["#0b6e75", "#f4a261"],
  ["#2a6f97", "#8ecae6"],
  ["#6a4c93", "#ffb703"],
  ["#2b9348", "#95d5b2"],
  ["#9c6644", "#ddb892"],
  ["#264653", "#e76f51"],
];

function validFragment(index: number): GeneratedItem {
  const ordinal = index + 1;
  const stem = TITLE_STEMS[index % TITLE_STEMS.length] ?? "海报片段";
  const variant = ["机制", "采样", "对照", "剖面", "统计"][index % 5] ?? "观察";
  const title = `${stem} · ${variant}`;
  const palette = PALETTES[index % PALETTES.length] ?? PALETTES[0]!;
  const accent = palette[0] ?? "#0b6e75";
  const secondary = palette[1] ?? "#f4a261";
  const fragmentId = `fragment-${String(ordinal).padStart(4, "0")}`;
  const shiftX = 4 + (index % 9);
  const shiftY = 3 + (index % 7);
  const circleX = 300 + (index % 35);
  const circleY = 82 + (index % 23);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300" role="img" aria-label="${title}"><defs><linearGradient id="grad-${ordinal}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${accent}"/><stop offset="1" stop-color="${secondary}"/></linearGradient></defs><g id="plot-${ordinal}" transform="translate(${shiftX} ${shiftY})"><path id="trace-${ordinal}" d="M 18 42 C 46 18 86 42 112 70 C 137 97 164 71 190 47 L 190 122 C 151 147 111 129 77 146 L 18 132 Z" fill="url(#grad-${ordinal})" opacity="0.9"/><path id="axis-${ordinal}" d="M 18 161 L 190 161 M 18 194 L 190 194 M 18 227 L 190 227" fill="none" stroke="${accent}" stroke-width="2"/><circle id="marker-${ordinal}" cx="${circleX}" cy="${circleY}" r="21" fill="${secondary}" opacity="0.72"/><path id="signal-${ordinal}" d="M 224 206 L 255 188 L 286 207 L 317 172 L 348 181 L 378 154" fill="none" stroke="${accent}" stroke-width="3"/></g><rect id="frame-${ordinal}" x="14" y="20" width="372" height="256" fill="none" stroke="#cbd5df" stroke-width="1"/></svg>`;

  const blocks: TextBlock[] = [
    {
      id: `body-${ordinal}`,
      kind: "body",
      x: 22,
      y: 20,
      width: 214,
      height: 42,
      fontSize: 13,
      lineHeight: 18,
      runs: [
        {
          text: "采样剖面显示局部梯度与潮位变化同步，样本间隔保持 2 cm。",
        },
      ],
    },
    {
      id: `formula-${ordinal}`,
      kind: "formula",
      x: 22,
      y: 72,
      width: 178,
      height: 48,
      fontSize: 17,
      lineHeight: 24,
      scale: 0.94,
      runs: [
        { text: "Ca" },
        { text: "2+", baseline: "super" },
        { text: " + CO" },
        { text: "3", baseline: "sub" },
        { text: "2− → CaCO" },
        { text: "3", baseline: "sub" },
        { text: " ↓" },
      ],
    },
    {
      id: `footnote-${ordinal}`,
      kind: "footnote",
      x: 230,
      y: 132,
      width: 148,
      height: 46,
      fontSize: 10,
      lineHeight: 14,
      runs: [
        {
          text: "注：上下标基线按结构式渲染，脚注保留独立行盒，修复时不改动其他片段。",
        },
      ],
    },
  ];
  const anchors: FragmentAnchor[] = [
    {
      id: `anchor-formula-${ordinal}`,
      target: `formula-${ordinal}`,
      label: "定位结构式",
    },
    {
      id: `anchor-note-${ordinal}`,
      target: `footnote-${ordinal}`,
      label: "查看脚注",
    },
  ];
  return {
    fragment: { id: fragmentId, title, svg, blocks, anchors },
    faults: [],
  };
}

function faultForIndex(
  index: number,
  fragment: PosterFragment,
): {
  category: IssueCategory;
  location: string;
  svg?: string;
  blocks?: TextBlock[];
  anchors?: FragmentAnchor[];
} | undefined {
  if (index % 6 !== 0) {
    return undefined;
  }
  const ordinal = index + 1;
  const rejectOrdinal = Math.floor(index / 6);
  const categoryIndex = rejectOrdinal % 6;
  if (categoryIndex === 0) {
    const useMissing = rejectOrdinal % 2 === 0;
    if (useMissing) {
      const location = `svg:missing-use-${ordinal}`;
      return {
        category: "svg-reference-out-of-bounds",
        location,
        svg: fragment.svg.replace(
          "</svg>",
          `<use id="missing-use-${ordinal}" href="#not-present-${ordinal}" x="24" y="242" width="38" height="18"/></svg>`,
        ),
      };
    }
    return {
      category: "svg-reference-out-of-bounds",
      location: `svg:outside-${ordinal}`,
      svg: fragment.svg.replace(
        "</svg>",
        `<path id="outside-${ordinal}" d="M 418 164 L 468 198 L 432 236 Z" fill="#e76f51"/></svg>`,
      ),
    };
  }
  if (categoryIndex === 1) {
    const stack = [1, 2, 3, 4, 5]
      .map(
        (depth) =>
          `<g id="stack-${depth}-${ordinal}" transform="translate(1 0)">`,
      )
      .join("");
    const closing = "</g>".repeat(5);
    return {
      category: "transform-stack-anomaly",
      location: `svg:stack-5-${ordinal}`,
      svg: fragment.svg.replace(
        "</svg>",
        `${stack}<path id="stacked-${ordinal}" d="M 232 34 L 292 48 L 276 94 L 218 78 Z" fill="#2a6f97"/>${closing}</svg>`,
      ),
    };
  }
  if (categoryIndex === 2) {
    const blocks = fragment.blocks.map((block) =>
      block.kind === "formula"
        ? { ...block, y: 70, width: 232, height: 92 }
        : block,
    );
    const location = [
      `text:formula-${ordinal}`,
      `text:footnote-${ordinal}`,
    ]
      .sort(compareStrings)
      .join(",");
    return {
      category: "text-block-overlap",
      location,
      blocks,
    };
  }
  if (categoryIndex === 3) {
    const missingId = `anchor-missing-${ordinal}`;
    return {
      category: "anchor-target-missing",
      location: `anchor:${missingId}`,
      anchors: [
        ...fragment.anchors,
        {
          id: missingId,
          target: `not-in-corpus-${ordinal}`,
          label: "失效目录项",
        },
      ],
    };
  }
  if (categoryIndex === 4) {
    const location = `svg:external-${ordinal}`;
    return {
      category: "external-resource-reference",
      location,
      svg: fragment.svg.replace(
        "</svg>",
        `<image id="external-${ordinal}" href="https://example.invalid/poster-logo.png" x="250" y="230" width="34" height="24"/></svg>`,
      ),
    };
  }
  const activeByEvent = rejectOrdinal % 2 === 0;
  if (activeByEvent) {
    return {
      category: "active-content",
      location: `svg:active-${ordinal}`,
      svg: fragment.svg.replace(
        "</svg>",
        `<rect id="active-${ordinal}" x="214" y="24" width="44" height="24" onclick="globalThis.__posterProbe=1"/></svg>`,
      ),
    };
  }
  return {
    category: "active-content",
    location: `svg:active-script-${ordinal}`,
    svg: fragment.svg.replace(
      "</svg>",
      `<script id="active-script-${ordinal}">globalThis.__posterProbe=1;</script></svg>`,
    ),
  };
}

function encodeSvg(svg: string, index: number): string {
  if (index % 17 === 0) {
    return svg
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }
  if (index % 23 === 0) {
    return encodeURIComponent(svg);
  }
  if (index % 29 === 0) {
    return svg
      .replace(/</g, "\\u003c")
      .replace(/>/g, "\\u003e")
      .replace(/&/g, "\\u0026");
  }
  return svg;
}

function generateItem(index: number): GeneratedItem {
  const base = validFragment(index);
  const fault = faultForIndex(index, base.fragment);
  if (!fault) {
    let peerIndex = index - 1;
    while (peerIndex >= 0 && peerIndex % 6 === 0) {
      peerIndex -= 1;
    }
    const peerAnchor =
      peerIndex >= 0 && index % 3 === 1
        ? [
            {
              id: `anchor-peer-${index + 1}`,
              target: `formula-${peerIndex + 1}`,
              label: "关联前一片段结构式",
            },
          ]
        : [];
    return {
      fragment: {
        ...base.fragment,
        svg: encodeSvg(base.fragment.svg, index),
        anchors: [...base.fragment.anchors, ...peerAnchor],
      },
      faults: [],
    };
  }
  return {
    fragment: {
      ...base.fragment,
      svg: encodeSvg(fault.svg ?? base.fragment.svg, index),
      blocks: fault.blocks ?? base.fragment.blocks,
      anchors: fault.anchors ?? base.fragment.anchors,
    },
    faults: [{ category: fault.category, location: fault.location }],
  };
}

function oracleDecision(item: GeneratedItem): ReferenceDecision {
  const issues: ReferenceIssue[] = [...item.faults].sort((left, right) => {
    const categoryOrder = compareStrings(left.category, right.category);
    return categoryOrder !== 0
      ? categoryOrder
      : compareStrings(left.location, right.location);
  });
  return {
    fragmentId: item.fragment.id,
    verdict: issues.length === 0 ? "release" : "reject",
    hierarchyStatus: issues.length === 0 ? "coherent" : "quarantined",
    issues,
  };
}

async function writeDataset(
  name: string,
  count: number,
): Promise<{
  fragmentsPath: string;
  referencePath: string;
  valid: number;
  rejected: number;
}> {
  const items: GeneratedItem[] = [];
  for (let index = 0; index < count; index += 1) {
    items.push(generateItem(index));
  }
  const fragmentsPath = resolve(CORPUS_DIR, `fragments.${name}.jsonl`);
  const referencePath = resolve(REFERENCE_DIR, `structure.${name}.jsonl`);
  const fragmentsBody = items.map((item) => JSON.stringify(item.fragment)).join("\n") + "\n";
  const referenceBody =
    items.map((item) => JSON.stringify(oracleDecision(item))).join("\n") + "\n";
  await writeFile(fragmentsPath, fragmentsBody, "utf8");
  await writeFile(referencePath, referenceBody, "utf8");
  return {
    fragmentsPath,
    referencePath,
    valid: items.filter((item) => item.faults.length === 0).length,
    rejected: items.filter((item) => item.faults.length > 0).length,
  };
}

async function main(): Promise<void> {
  await mkdir(CORPUS_DIR, { recursive: true });
  await mkdir(REFERENCE_DIR, { recursive: true });
  const datasets = {
    baseline: await writeDataset("baseline", 360),
    scale3: await writeDataset("scale3", 1080),
    batch3000: await writeDataset("batch3000", 3000),
    batch12000: await writeDataset("batch12000", 12000),
  };
  const manifest = {
    generatedBy: "scripts/generate-corpus.ts",
    independence:
      "Reference decisions are emitted from explicit fault assignments at generation time; src/validator.ts does not import this generator.",
    datasets: Object.fromEntries(
      await Promise.all(
        Object.entries(datasets).map(async ([name, dataset]) => {
          const fragments = await fileManifest(dataset.fragmentsPath);
          const reference = await fileManifest(dataset.referencePath);
          return [
            name,
            {
              fragments: {
                path: `corpus/fragments.${name}.jsonl`,
                ...fragments,
                count: dataset.valid + dataset.rejected,
                valid: dataset.valid,
                rejected: dataset.rejected,
              },
              reference: {
                path: `reference/structure.${name}.jsonl`,
                ...reference,
                count: dataset.valid + dataset.rejected,
              },
            },
          ];
        }),
      ),
    ),
  };
  await writeFile(
    resolve(CORPUS_DIR, "manifest.json"),
    `${JSON.stringify(manifest, null, 2)}\n`,
    "utf8",
  );
  process.stdout.write(`${JSON.stringify(manifest.datasets, null, 2)}\n`);
}

await main();
