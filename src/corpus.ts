import { mkdir, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import type {
  CorpusManifest,
  DefectKind,
  ExpectedPresentation,
  FragmentManifestEntry,
  LegendItem,
  OutlinePrimitive,
  ReferenceDecision,
} from "./types.js";
import {
  ensureDir,
  escapeXml,
  sha256,
  stableStringify,
  writeJson,
  writeJsonl,
} from "./util.js";

const LABEL_SETS: string[][] = [
  ["ENTRY", "RAMP", "ROOM 1", "DESK", "WC", "LIFT"],
  ["ENTRY", "RAMP", "ROOM A", "SERVICE", "WC", "LIFT"],
  ["ENTRY", "STEPFREE", "ROOM B", "DESK", "WC", "LIFT"],
  ["ENTRY", "RAMP", "STUDIO", "DESK", "WC", "LIFT"],
  ["ENTRY", "RAMP", "ROOM 2", "INFO", "WC", "LIFT"],
  ["ENTRY", "RAMP", "HALL", "DESK", "WC", "LIFT"],
  ["ENTRY", "PATH", "ROOM C", "DESK", "WC", "LIFT"],
  ["ENTRY", "RAMP", "LOUNGE", "DESK", "WC", "LIFT"],
];

const PALETTES: Array<{
  wall: string;
  roof: string;
  stroke: string;
  accent: string;
  tree: string;
  path: string;
}> = [
  {
    wall: "#e9f2f9",
    roof: "#c8dfef",
    stroke: "#2d5d7e",
    accent: "#0d6e78",
    tree: "#8fb46a",
    path: "#d6e6ef",
  },
  {
    wall: "#f1eee4",
    roof: "#dfd4bb",
    stroke: "#66553a",
    accent: "#9a5b19",
    tree: "#82a35a",
    path: "#efe8d7",
  },
  {
    wall: "#edf0f5",
    roof: "#d4dae7",
    stroke: "#41516c",
    accent: "#405e9c",
    tree: "#7fa678",
    path: "#e1e7ef",
  },
  {
    wall: "#f6ecec",
    roof: "#ecd3d3",
    stroke: "#7a3f46",
    accent: "#a13848",
    tree: "#8aa56b",
    path: "#efdede",
  },
];

const DEFECT_BY_FAMILY: Readonly<Record<number, DefectKind>> = {
  7: "external-source",
  11: "inline-cascade",
  15: "fragment-shift",
  23: "external-source",
  27: "external-resource",
  31: "fragment-text",
  35: "active-content",
  39: "external-source",
  43: "fragment-missing",
};

const EXTERNAL_SOURCES = [
  "https://cdn.poster.example.invalid/facility/plan.svg",
  "https://maps.example.invalid/facility/plan.svg",
  "https://intranet.example.invalid/media/facility-plan.svg",
];

export const BASELINE_COUNT = 48;
export const SCALE3_COUNT = 144;
export const FAMILY_COUNT = 48;

export function defectForFamily(family: number): DefectKind {
  return DEFECT_BY_FAMILY[family] ?? "none";
}

export function isRejectDefect(defect: DefectKind): boolean {
  return defect !== "none";
}

export function referenceReason(
  defect: DefectKind,
): ReferenceDecision["reason"] {
  if (defect === "none") {
    return "none";
  }
  if (
    defect === "external-source" ||
    defect === "external-resource" ||
    defect === "active-content"
  ) {
    return "external-source-out-of-bounds";
  }
  return "fragment-reuse-presentation-deviation";
}

interface GenerateArgs {
  corpusId: "baseline" | "scale3";
  index: number;
}

interface GeneratedSample {
  entry: FragmentManifestEntry;
  svg: string;
  expected: ExpectedPresentation;
}

function fragmentId(corpusId: "baseline" | "scale3", index: number): string {
  const prefix = corpusId === "baseline" ? "f" : "s";
  return `${prefix}-${String(index + 1).padStart(3, "0")}`;
}

function familyFor(corpusId: "baseline" | "scale3", index: number): number {
  return corpusId === "baseline" ? index : index % FAMILY_COUNT;
}

function editionFor(index: number): number {
  return Math.floor(index / FAMILY_COUNT);
}

function makeSample(args: GenerateArgs): GeneratedSample {
  const { corpusId, index } = args;
  const family = familyFor(corpusId, index);
  const edition = editionFor(index);
  const id = fragmentId(corpusId, index);
  const groupId = `facility-${id}`;
  const palette = PALETTES[family % PALETTES.length] ?? PALETTES[0]!;
  const labels = LABEL_SETS[family % LABEL_SETS.length] ?? LABEL_SETS[0]!;
  const defect = defectForFamily(family);
  const letter = String.fromCharCode(65 + (family % 6));
  const planNumber = String(family + 1).padStart(2, "0");
  const editionSuffix = edition > 0 ? ` E${edition + 1}` : "";
  const title = `FACILITY PLAN ${letter}-${planNumber}${editionSuffix}`;

  const bx = 48 + ((family * 3) % 16);
  const by = 92 + ((family * 5) % 9);
  const bw = 208 + ((family * 7) % 30);
  const bh = 88 + ((family * 11) % 17);
  const peakX = bx + Math.round(bw * 0.5);
  const peakY = by - 38 - (family % 7);
  const doorX = Math.round(bx + bw / 2 - 13);
  const doorY = by + bh - 35;
  const roofOverhang = 10;

  const buildingPath = [
    `M ${bx} ${by + bh}`,
    `L ${bx} ${by}`,
    `L ${peakX} ${peakY}`,
    `L ${bx + bw} ${by}`,
    `L ${bx + bw} ${by + bh}`,
    "Z",
  ].join(" ");
  const roofPath = [
    `M ${bx - roofOverhang} ${by}`,
    `L ${peakX} ${peakY - 5}`,
    `L ${bx + bw + roofOverhang} ${by}`,
  ].join(" ");
  const rampPath = [
    `M ${doorX + 30} ${by + bh - 2}`,
    `L ${doorX + 66} ${by + bh + 18}`,
    `L ${doorX + 72} ${by + bh + 18}`,
    `L ${doorX + 36} ${by + bh - 2}`,
    "Z",
  ].join(" ");

  const windowRects = [0, 1, 2].map((windowIndex) => {
    const x = bx + 18 + windowIndex * 58;
    const y = by + 26 + ((windowIndex + family) % 2) * 3;
    return { x, y, width: 30, height: 22 };
  });

  const treeCount = 2 + (family % 3);
  const trees = Array.from({ length: treeCount }, (_, treeIndex) => {
    const radius = 9 + ((family + treeIndex) % 4);
    const x = bx + bw + 18 + treeIndex * 22;
    const y = by + bh - 6 - ((treeIndex + family) % 2) * 5;
    return { x, y, radius };
  });

  const outlinePrimitives: OutlinePrimitive[] = [
    {
      kind: "path",
      geometry: buildingPath,
    },
    {
      kind: "path",
      geometry: roofPath,
    },
    {
      kind: "polygon",
      geometry: rampPath,
    },
    ...windowRects.map((rect) => ({
      kind: "rect" as const,
      geometry: `${rect.x},${rect.y},${rect.width},${rect.height}`,
    })),
    {
      kind: "rect",
      geometry: `${doorX},${doorY},26,35`,
    },
    ...trees.map((tree) => ({
      kind: "circle" as const,
      geometry: `${tree.x},${tree.y},${tree.radius}`,
    })),
  ];

  const legendRegion = { x: 20, y: 218, width: 360, height: 66 };
  const rowBaselines = [233, 253, 273];
  const legendItems: LegendItem[] = labels.map((label, labelIndex) => {
    const column = labelIndex % 2;
    const row = Math.floor(labelIndex / 2);
    const x = column === 0 ? 34 : 198;
    const y = rowBaselines[row] ?? 233;
    return {
      label,
      color: [
        palette.accent,
        "#3f7f5f",
        "#b5691b",
        "#5a6f86",
        "#7a4e8e",
        "#a53d4e",
      ][labelIndex % 6]!,
      x,
      y,
    };
  });

  const legendSvg = [
    `<rect x="${legendRegion.x}" y="${legendRegion.y}" width="${legendRegion.width}" height="${legendRegion.height}" rx="5" fill="#f7fafc" stroke="#c5d3df"/>`,
    ...legendItems.map(
      (item) =>
        `<rect x="${item.x}" y="${item.y - 8}" width="10" height="10" fill="${item.color}"/>` +
        `<text x="${item.x + 16}" y="${item.y}" font-family="DejaVu Sans, Liberation Sans, Arial, sans-serif" font-size="10.5" fill="#21384a">${escapeXml(item.label)}</text>`,
    ),
  ].join("\n    ");

  const contentSvg = [
    `<text x="20" y="30" font-family="DejaVu Sans, Liberation Sans, Arial, sans-serif" font-size="15" font-weight="700" fill="#142b3d">${escapeXml(title)}</text>`,
    `<rect x="20" y="40" width="360" height="2" fill="${palette.accent}" opacity="0.75"/>`,
    `<path d="${buildingPath}" fill="${palette.wall}" stroke="${palette.stroke}" stroke-width="2"/>`,
    `<path d="${roofPath}" fill="none" stroke="${palette.roof}" stroke-width="7" stroke-linecap="round"/>`,
    `<path d="${rampPath}" fill="${palette.path}" stroke="${palette.stroke}" stroke-width="1.5"/>`,
    ...windowRects.map(
      (rect) =>
        `<rect x="${rect.x}" y="${rect.y}" width="${rect.width}" height="${rect.height}" fill="#cfe6f3" stroke="${palette.stroke}" stroke-width="1.5"/>`,
    ),
    `<rect x="${doorX}" y="${doorY}" width="26" height="35" fill="${palette.accent}" stroke="${palette.stroke}" stroke-width="1.5"/>`,
    ...trees.map(
      (tree) =>
        `<line x1="${tree.x}" y1="${tree.y + tree.radius}" x2="${tree.x}" y2="${tree.y + tree.radius + 9}" stroke="#6f5b3f" stroke-width="2"/>` +
        `<circle cx="${tree.x}" cy="${tree.y}" r="${tree.radius}" fill="${palette.tree}" stroke="#5f7e43" stroke-width="1.5"/>`,
    ),
    `<g class="legend-panel">${legendSvg}</g>`,
  ].join("\n    ");

  let extra = "";
  if (defect === "external-resource") {
    extra =
      `\n    <image x="${bx + bw + 8}" y="54" width="58" height="38" href="https://tracker.example.invalid/poster-pixel.png"/>`;
  }
  if (defect === "active-content") {
    extra =
      `\n    <script>window.__facilityPosterExecuted=(window.__facilityPosterExecuted||0)+1;</script>`;
  }

  let svg = [
    `<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300"${defect === "active-content" ? ' onload="window.__facilityPosterLoaded=(window.__facilityPosterLoaded||0)+1"' : ""}>`,
    `  <g id="${groupId}">`,
    `    ${contentSvg}${extra}`,
    "  </g>",
    "</svg>",
  ].join("\n");

  if (defect === "fragment-missing") {
    // The visible canvas is still canonical. Only the public fragment identifier
    // points at a non-existent target, so the use-based page goes blank.
    // Nothing is changed in the source SVG.
  }

  const fragmentRef =
    defect === "fragment-missing"
      ? `#facility-${id}-missing`
      : `#${groupId}`;
  const declaredSource =
    defect === "external-source"
      ? {
          mode: "external" as const,
          uri: EXTERNAL_SOURCES[family % EXTERNAL_SOURCES.length]!,
        }
      : {
          mode: "external" as const,
          uri: `/assets/fragments/${id}.svg`,
        };

  const expected: ExpectedPresentation = {
    outline: {
      viewBox: [0, 0, 400, 300],
      primitives: outlinePrimitives,
      primitiveCount: outlinePrimitives.length,
    },
    legend: {
      labels,
      region: legendRegion,
      rowBaselines,
      fontSize: 10.5,
    },
    contentBBox: {
      x: 20,
      y: 18,
      width: 360,
      height: 266,
    },
  };

  return {
    svg,
    expected,
    entry: {
      id,
      family,
      edition,
      title,
      svgFile: `${corpusId}/${id}.svg`,
      svgSha256: sha256(svg),
      fragmentRef,
      declaredSource,
      defect,
      expected,
    },
  };
}

export async function generateCorpus(
  corpusId: "baseline" | "scale3",
  outRoot = resolve(process.cwd(), "fixtures"),
): Promise<CorpusManifest> {
  const count = corpusId === "baseline" ? BASELINE_COUNT : SCALE3_COUNT;
  const corpusDir = resolve(outRoot, corpusId);
  await ensureDir(corpusDir);
  const fragments: FragmentManifestEntry[] = [];
  const referenceDecisions: ReferenceDecision[] = [];

  for (let index = 0; index < count; index += 1) {
    const sample = makeSample({ corpusId, index });
    await writeFile(
      resolve(corpusDir, `${sample.entry.id}.svg`),
      `${sample.svg}\n`,
      "utf8",
    );
    fragments.push(sample.entry);
    referenceDecisions.push({
      fragmentId: sample.entry.id,
      verdict: isRejectDefect(sample.entry.defect) ? "reject" : "release",
      defect: sample.entry.defect,
      reason: referenceReason(sample.entry.defect),
    });
  }

  const manifest: CorpusManifest = {
    schemaVersion: 1,
    corpusId,
    generatedAt: "2026-12-09T00:00:00.000Z",
    sourcePolicy: {
      origin: "http://127.0.0.1:4173",
      pathPrefix: "/assets/fragments/",
      description:
        "Only same-origin files under the local fragment asset path are authorized.",
    },
    fragments,
  };

  const manifestPath = resolve(corpusDir, "manifest.json");
  await writeJson(manifestPath, manifest);
  await writeJsonl(
    resolve(process.cwd(), `corpus/fragments.${corpusId}.jsonl`),
    fragments,
  );
  await writeJsonl(
    resolve(process.cwd(), `reference/decisions.${corpusId}.jsonl`),
    referenceDecisions,
  );

  return manifest;
}

export async function writeCorpusIndex(
  manifests: CorpusManifest[],
): Promise<void> {
  const corpusIndex = {
    schemaVersion: 1,
    generatedAt: "2026-12-09T00:00:00.000Z",
    corpora: manifests.map((manifest) => ({
      corpusId: manifest.corpusId,
      manifestPath: `fixtures/${manifest.corpusId}/manifest.json`,
      fragments: manifest.fragments.length,
      release: manifest.fragments.filter(
        (fragment) => !isRejectDefect(fragment.defect),
      ).length,
      reject: manifest.fragments.filter((fragment) =>
        isRejectDefect(fragment.defect),
      ).length,
      defectCounts: countDefects(manifest),
    })),
  };
  await writeJson(resolve(process.cwd(), "corpus/manifest.json"), corpusIndex);
  await writeFile(
    resolve(process.cwd(), "corpus/README.md"),
    [
      "# Corpus",
      "",
      "`fixtures/` 是可编辑的本地海报片段样本与期望呈现字段；",
      "`corpus/` 是由样本生成、供发布与审计使用的逐片段清单；",
      "`reference/` 是由生成阶段独立写出的两档参考结论，判定器不读取该文件作为裁定依据。",
      "",
    ].join("\n"),
    "utf8",
  );
  await mkdir(resolve(process.cwd(), "reference"), { recursive: true });
}

function countDefects(
  manifest: CorpusManifest,
): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const fragment of manifest.fragments) {
    counts[fragment.defect] = (counts[fragment.defect] ?? 0) + 1;
  }
  return counts;
}

export async function readCorpusManifest(
  corpusId: "baseline" | "scale3",
): Promise<CorpusManifest> {
  const path = resolve(process.cwd(), `fixtures/${corpusId}/manifest.json`);
  return JSON.parse(await readFileUtf8(path)) as CorpusManifest;
}

async function readFileUtf8(path: string): Promise<string> {
  const { readFile } = await import("node:fs/promises");
  return readFile(path, "utf8");
}

export function corpusManifestHash(manifest: CorpusManifest): string {
  return sha256(stableStringify(manifest));
}
