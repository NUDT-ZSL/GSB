import {
  CATALOG_PATH_PREFIX,
  type ScopeVerdict,
} from "./codec.js";

export interface SourceBatch {
  id: string;
  title: string;
  region: string;
  code: string;
  archiveHost: string;
}

export interface EncodingProfile {
  depth: number;
  encoded: boolean;
  methods: string[];
  scenario?: string;
}

export interface FragmentExpectation {
  placeName: string;
  sheetNo: string;
  visiblePlaceText: string;
  linkText: string;
  declaredPath: string;
  expectedHref: string;
  decision: "release" | "quarantine";
  scope: ScopeVerdict;
}

export interface MapFragment {
  id: string;
  batchId: string;
  sequence: number;
  placeName: string;
  annotation: string;
  sheetNo: string;
  linkText: string;
  declaredPath: string;
  rawHref: string;
  richHtml: string;
  encoding: EncodingProfile;
  riskClass: "legal" | "external-host" | "lookalike-host" | "userinfo-host" | "dangerous-scheme" | "non-catalog-path" | "tracker-markup";
  expectation: FragmentExpectation;
}

export interface CorpusFile {
  schemaVersion: 1;
  seed: number;
  generatedBy: string;
  profile: { maxDepth: number; encodedRatio: number; fragmentCount: number };
  authorizedScope: {
    scheme: "http" | "https";
    logicalHosts: string[];
    pathPrefix: string;
    publishedHost: string;
  };
  batches: SourceBatch[];
  fragments: MapFragment[];
}

export interface EvaluationScenario {
  id: string;
  label: string;
  maxDepth: number;
  encodedRatio: number;
  batches: SourceBatch[];
  fragments: MapFragment[];
}

export interface EvaluationFile {
  schemaVersion: 1;
  seed: number;
  scenarios: EvaluationScenario[];
}

export interface MatrixProfile {
  id: string;
  viewport: { width: number; height: number; label: string };
  bandwidth: {
    id: "broadband" | "weak";
    label: string;
    downloadThroughputBps: number;
    uploadThroughputBps: number;
    latencyMs: number;
  };
  quantityTier: { id: "base" | "triple"; label: string; multiplier: number };
}

export const SOURCE_BATCHES: SourceBatch[] = [
  { id: "BATCH-GSB-01", title: "西北纬带图幅批次", region: "西北", code: "NW", archiveHost: "maps.gsb.local" },
  { id: "BATCH-GSB-02", title: "东北平原图幅批次", region: "东北", code: "NE", archiveHost: "maps.gsb.local" },
  { id: "BATCH-GSB-03", title: "华北山地图幅批次", region: "华北", code: "WN", archiveHost: "maps.gsb.local" },
  { id: "BATCH-GSB-04", title: "华东水网图幅批次", region: "华东", code: "EN", archiveHost: "archive.gsb.local" },
  { id: "BATCH-GSB-05", title: "华中丘陵图幅批次", region: "华中", code: "CN", archiveHost: "maps.gsb.local" },
  { id: "BATCH-GSB-06", title: "华南海岸图幅批次", region: "华南", code: "CS", archiveHost: "maps.gsb.local" },
  { id: "BATCH-GSB-07", title: "西南峡谷图幅批次", region: "西南", code: "SW", archiveHost: "archive.gsb.local" },
  { id: "BATCH-GSB-08", title: "青藏高原图幅批次", region: "青藏", code: "QZ", archiveHost: "maps.gsb.local" },
  { id: "BATCH-GSB-09", title: "内蒙古高原图幅批次", region: "内蒙", code: "IM", archiveHost: "maps.gsb.local" },
  { id: "BATCH-GSB-10", title: "海岛与礁屿图幅批次", region: "海岛", code: "IS", archiveHost: "archive.gsb.local" },
];

const PLACE_ROOTS = [
  "北邙山", "黑水峪", "楼兰故道", "祁连雪线", "江淮水网",
  "岭南丘陵", "辽西走廊", "滇西峡谷", "东海岛链", "河西走廊",
];

const PLACE_FEATURES = [
  "古道", "界碑", "河口", "烽燧", "驿站",
  "盐池", "断崖", "渡口", "城关", "测绘原点",
];

const SPECIAL_SUFFIXES = [
  "（A&B 复核区）",
  "〈嵌套标记点〉",
  "“老图”对照段",
  "<测绘注记>",
  "12°34′ 第3/4号",
  "（含 & 实体）",
];

function escapeHtml(input: string): string {
  return input
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function htmlEntityEncodeRound(input: string): string {
  return input
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;")
    .replace(/\//g, "&#x2F;")
    .replace(/:/g, "&#x3A;");
}

function percentEncodeRound(input: string): string {
  return encodeURIComponent(input);
}

function applyEncoding(value: string, methods: string[]): string {
  let current = value;
  for (const method of methods) {
    if (method === "percent") {
      current = percentEncodeRound(current);
    } else if (method === "html-entity") {
      current = htmlEntityEncodeRound(current);
    }
  }
  return current;
}

function depthMethods(depth: number, batchIndex: number, variant: number): string[] {
  if (depth <= 1) {
    return [(batchIndex + variant) % 2 === 0 ? "percent" : "html-entity"];
  }
  if (depth === 2) {
    if (batchIndex % 3 === 0) {
      return ["html-entity", "percent"];
    }
    return Array.from({ length: 2 }, () => (batchIndex % 2 === 0 ? "percent" : "html-entity"));
  }
  const stacks: string[][] = [
    ["percent", "percent", "percent"],
    ["html-entity", "html-entity", "html-entity"],
    ["html-entity", "percent", "percent"],
    ["html-entity", "html-entity", "percent"],
  ];
  return stacks[batchIndex % stacks.length]!.slice(0, Math.min(3, depth));
}

type SlotKind =
  | "legal-path-plain"
  | "legal-encoded-1"
  | "legal-protocol-plain"
  | "legal-encoded-2"
  | "anomaly-plain"
  | "legal-absolute-plain"
  | "legal-encoded-3"
  | "legal-other-plain"
  | "anomaly-encoded"
  | "legal-special-markup";

function slotKind(sequence: number): SlotKind {
  return [
    "legal-path-plain",
    "legal-encoded-1",
    "legal-protocol-plain",
    "legal-encoded-2",
    "anomaly-plain",
    "legal-absolute-plain",
    "legal-encoded-3",
    "legal-other-plain",
    "anomaly-encoded",
    "legal-special-markup",
  ][sequence % 10] as SlotKind;
}

interface BuiltLink {
  rawHref: string;
  expectedScope: ScopeVerdict;
  expectedDecision: "release" | "quarantine";
  riskClass: MapFragment["riskClass"];
  encoding: EncodingProfile;
}

function buildLinkForSlot(
  batch: SourceBatch,
  batchIndex: number,
  sequence: number,
  sheetNo: string,
  maxDepth: number,
  forcedKind?: SlotKind,
): BuiltLink {
  const kind = forcedKind ?? slotKind(sequence);
  const declaredPath = `${CATALOG_PATH_PREFIX}${sheetNo}`;
  const canonicalPath = declaredPath;

  const legalBaseChoices = [
    canonicalPath,
    `//${batch.archiveHost}${canonicalPath}`,
    `https://${batch.archiveHost}${canonicalPath}`,
    canonicalPath,
    `//${batch.archiveHost}${canonicalPath}`,
    `https://${batch.archiveHost}${canonicalPath}`,
  ];

  if (kind.startsWith("legal")) {
    let depth = 0;
    if (kind === "legal-encoded-1") {
      depth = Math.min(1, maxDepth);
    } else if (kind === "legal-encoded-2") {
      depth = Math.min(2, maxDepth);
    } else if (kind === "legal-encoded-3") {
      depth = Math.min(3, maxDepth);
    }
    const baseIndex = sequence % legalBaseChoices.length;
    const base = legalBaseChoices[baseIndex]!;
    const methods = depthMethods(depth, batchIndex, sequence);
    const rawHref = depth === 0 ? base : applyEncoding(base, methods);
    return {
      rawHref,
      expectedScope: "authorized",
      expectedDecision: "release",
      riskClass: "legal",
      encoding: { depth, encoded: depth > 0, methods },
    };
  }

  const anomalyTemplates: Array<{
    base: string;
    scope: ScopeVerdict;
    riskClass: MapFragment["riskClass"];
  }> = [
    {
      base: `https://map-tracker.example.net/collect?sheet=${sheetNo}`,
      scope: "external-host",
      riskClass: "external-host",
    },
    {
      base: `//map-update.example.test/tiles/${sheetNo}.png`,
      scope: "external-host",
      riskClass: "external-host",
    },
    {
      base: `https://${batch.archiveHost}.evil.test${canonicalPath}`,
      scope: "external-host",
      riskClass: "lookalike-host",
    },
    {
      base: `https://${batch.archiveHost}@archive-redirect.example.org${canonicalPath}`,
      scope: "external-host",
      riskClass: "userinfo-host",
    },
    {
      base: `javascript:window.__GSB_FRAGMENT_SCRIPT_CANARY__="${sheetNo}"`,
      scope: "dangerous-scheme",
      riskClass: "dangerous-scheme",
    },
    {
      base: `https://${batch.archiveHost}/admin/sheet-permissions/${sheetNo}`,
      scope: "non-catalog-path",
      riskClass: "non-catalog-path",
    },
  ];

  const templateIndex = (batchIndex + sequence) % anomalyTemplates.length;
  const template = anomalyTemplates[templateIndex]!;
  let depth = 0;
  if (kind === "anomaly-encoded") {
    depth = Math.min(maxDepth, 1 + (batchIndex % 3));
  }
  const methods = depthMethods(depth, batchIndex + 2, sequence);
  const rawHref = depth === 0 ? template.base : applyEncoding(template.base, methods);
  return {
    rawHref,
    expectedScope: template.scope,
    expectedDecision: "quarantine",
    riskClass: template.riskClass,
    encoding: { depth, encoded: depth > 0, methods },
  };
}

function buildRichHtml(fragment: MapFragment): string {
  const place = escapeHtml(fragment.placeName);
  const annotation = escapeHtml(fragment.annotation);
  const link = escapeHtml(fragment.linkText);
  const attackMarkup: string[] = [];

  if (fragment.riskClass === "external-host" || fragment.riskClass === "tracker-markup") {
    attackMarkup.push(
      `<img class="tracking-pixel" src="https://tracker.example.net/pixel.gif?f=${encodeURIComponent(fragment.id)}" alt="" onerror="window.__GSB_IMG_CANARY__='${fragment.id}'">`,
    );
    attackMarkup.push(
      `<script>window.__GSB_FRAGMENT_SCRIPT_CANARY__="${fragment.id}";</script>`,
    );
  }
  if (fragment.riskClass === "dangerous-scheme") {
    attackMarkup.push(`<svg class="injected-svg" onload="window.__GSB_SVG_CANARY__='${fragment.id}'"></svg>`);
  }
  if (fragment.sequence % 10 === 9) {
    attackMarkup.push(
      `<p class="special-style-note" onclick="window.__GSB_CLICK_CANARY__='${fragment.id}'" style="color: #174a7c; font-weight: 700; text-decoration: underline;">嵌套样式与特殊注记 ${annotation}</p>`,
    );
  }

  return [
    `<!-- editor fragment ${fragment.id}: source=${fragment.batchId} -->`,
    `<p class="map-place note-line" lang="zh-CN"><strong class="place-label">地名注记：</strong><span class="place-name-inline">${place}</span><em class="annotation-mark">${annotation}</em></p>`,
    `<p class="map-sheet note-line">图幅编号：<code class="sheet-code">${fragment.sheetNo}</code></p>`,
    `<p class="map-link-line"><a class="editor-map-link" href="${fragment.rawHref}" data-editor-id="${fragment.id}">${link}</a></p>`,
    ...attackMarkup,
  ].join("\n");
}

export function createFragment(
  batch: SourceBatch,
  batchIndex: number,
  sequence: number,
  maxDepth = 3,
  scenario?: string,
  encodedRatio = 0.4,
): MapFragment {
  const globalNumber = batchIndex * 1000 + sequence + 1;
  const sheetNo = `GSB-${batch.code}-${String(sequence + 1).padStart(3, "0")}`;
  const placeRoot = PLACE_ROOTS[batchIndex % PLACE_ROOTS.length]!;
  const feature = PLACE_FEATURES[(batchIndex + sequence) % PLACE_FEATURES.length]!;
  const special = SPECIAL_SUFFIXES[sequence % SPECIAL_SUFFIXES.length]!;
  const placeName = `${batch.region}${placeRoot}${feature}`;
  const annotation = sequence % 5 === 4 ? special : `注记层 ${String(globalNumber).padStart(4, "0")} · 公开版`;
  const linkText = `馆藏图幅 ${sheetNo}`;
  const declaredPath = `${CATALOG_PATH_PREFIX}${sheetNo}`;
  const rawKind = slotKind(sequence);
  const kind: SlotKind =
    encodedRatio <= 0.2 &&
    (rawKind === "legal-encoded-2" || rawKind === "legal-encoded-3")
      ? "legal-other-plain"
      : rawKind;
  const link = buildLinkForSlot(batch, batchIndex, sequence, sheetNo, maxDepth, kind);
  const id = scenario ? `${scenario}-${batch.id}-${String(sequence + 1).padStart(4, "0")}` : `${batch.id}-F${String(sequence + 1).padStart(3, "0")}`;

  const fragment: MapFragment = {
    id,
    batchId: batch.id,
    sequence,
    placeName,
    annotation,
    sheetNo,
    linkText,
    declaredPath,
    rawHref: link.rawHref,
    richHtml: "",
    encoding: link.encoding,
    riskClass: link.riskClass,
    expectation: {
      placeName,
      sheetNo,
      visiblePlaceText: `${placeName}${annotation}`,
      linkText,
      declaredPath,
      expectedHref: link.expectedDecision === "release" ? declaredPath : "",
      decision: link.expectedDecision,
      scope: link.expectedScope,
    },
  };
  fragment.richHtml = buildRichHtml(fragment);
  return fragment;
}

export function createCorpus(): CorpusFile {
  const fragments = SOURCE_BATCHES.flatMap((batch, batchIndex) =>
    Array.from({ length: 10 }, (_, sequence) => createFragment(batch, batchIndex, sequence, 3)),
  );
  return {
    schemaVersion: 1,
    seed: 20261210,
    generatedBy: "src/core/corpus.ts",
    profile: { maxDepth: 3, encodedRatio: 0.4, fragmentCount: fragments.length },
    authorizedScope: {
      scheme: "http",
      logicalHosts: ["maps.gsb.local", "archive.gsb.local"],
      pathPrefix: CATALOG_PATH_PREFIX,
      publishedHost: "127.0.0.1:dynamic-port",
    },
    batches: SOURCE_BATCHES,
    fragments,
  };
}

export function createEvaluationFile(): EvaluationFile {
  const scenarios: EvaluationScenario[] = [
    {
      id: "depth1-encoded20",
      label: "一层编码 / 20% 编码片段对照",
      maxDepth: 1,
      encodedRatio: 0.2,
      batches: SOURCE_BATCHES,
      fragments: SOURCE_BATCHES.flatMap((batch, batchIndex) =>
        Array.from({ length: 100 }, (_, sequence) =>
          createFragment(batch, batchIndex, sequence, 1, "E1", 0.2),
        ),
      ),
    },
    {
      id: "depth3-encoded40",
      label: "三层嵌套 / 40% 编码片段压力",
      maxDepth: 3,
      encodedRatio: 0.4,
      batches: SOURCE_BATCHES,
      fragments: SOURCE_BATCHES.flatMap((batch, batchIndex) =>
        Array.from({ length: 100 }, (_, sequence) =>
          createFragment(batch, batchIndex, sequence, 3, "E3", 0.4),
        ),
      ),
    },
  ];
  return { schemaVersion: 1, seed: 20261210 + 7, scenarios };
}

export const MATRIX_PROFILES: MatrixProfile[] = [
  {
    id: "desktop-broadband-base",
    viewport: { width: 1440, height: 900, label: "desktop-1440x900" },
    bandwidth: { id: "broadband", label: "宽带 50Mbps/20ms", downloadThroughputBps: 50_000_000 / 8, uploadThroughputBps: 10_000_000 / 8, latencyMs: 20 },
    quantityTier: { id: "base", label: "基准 100 片段", multiplier: 1 },
  },
  {
    id: "desktop-weak-base",
    viewport: { width: 1440, height: 900, label: "desktop-1440x900" },
    bandwidth: { id: "weak", label: "弱网 1.5Mbps/300ms", downloadThroughputBps: 1_500_000 / 8, uploadThroughputBps: 300_000 / 8, latencyMs: 300 },
    quantityTier: { id: "base", label: "基准 100 片段", multiplier: 1 },
  },
  {
    id: "mobile-broadband-base",
    viewport: { width: 390, height: 844, label: "mobile-390x844" },
    bandwidth: { id: "broadband", label: "宽带 50Mbps/20ms", downloadThroughputBps: 50_000_000 / 8, uploadThroughputBps: 10_000_000 / 8, latencyMs: 20 },
    quantityTier: { id: "base", label: "基准 100 片段", multiplier: 1 },
  },
  {
    id: "mobile-weak-base",
    viewport: { width: 390, height: 844, label: "mobile-390x844" },
    bandwidth: { id: "weak", label: "弱网 1.5Mbps/300ms", downloadThroughputBps: 1_500_000 / 8, uploadThroughputBps: 300_000 / 8, latencyMs: 300 },
    quantityTier: { id: "base", label: "基准 100 片段", multiplier: 1 },
  },
  {
    id: "desktop-broadband-triple",
    viewport: { width: 1440, height: 900, label: "desktop-1440x900" },
    bandwidth: { id: "broadband", label: "宽带 50Mbps/20ms", downloadThroughputBps: 50_000_000 / 8, uploadThroughputBps: 10_000_000 / 8, latencyMs: 20 },
    quantityTier: { id: "triple", label: "三倍 300 片段", multiplier: 3 },
  },
  {
    id: "desktop-weak-triple",
    viewport: { width: 1440, height: 900, label: "desktop-1440x900" },
    bandwidth: { id: "weak", label: "弱网 1.5Mbps/300ms", downloadThroughputBps: 1_500_000 / 8, uploadThroughputBps: 300_000 / 8, latencyMs: 300 },
    quantityTier: { id: "triple", label: "三倍 300 片段", multiplier: 3 },
  },
  {
    id: "mobile-broadband-triple",
    viewport: { width: 390, height: 844, label: "mobile-390x844" },
    bandwidth: { id: "broadband", label: "宽带 50Mbps/20ms", downloadThroughputBps: 50_000_000 / 8, uploadThroughputBps: 10_000_000 / 8, latencyMs: 20 },
    quantityTier: { id: "triple", label: "三倍 300 片段", multiplier: 3 },
  },
  {
    id: "mobile-weak-triple",
    viewport: { width: 390, height: 844, label: "mobile-390x844" },
    bandwidth: { id: "weak", label: "弱网 1.5Mbps/300ms", downloadThroughputBps: 1_500_000 / 8, uploadThroughputBps: 300_000 / 8, latencyMs: 300 },
    quantityTier: { id: "triple", label: "三倍 300 片段", multiplier: 3 },
  },
];

export function expandQuantity(fragments: MapFragment[], tier: "base" | "triple"): MapFragment[] {
  if (tier === "base") {
    return fragments;
  }
  return fragments.flatMap((fragment) =>
    [0, 1, 2].map((copy) => {
      if (copy === 0) {
        return fragment;
      }
      return {
        ...fragment,
        id: `${fragment.id}__scale-copy-${copy + 1}`,
      };
    }),
  );
}
