import { readJson, writeJson, writeJsonl, writeText, pathFromRoot, round } from "../src/util.js";
import { processFragment } from "../src/core/process.js";
import type { CorpusFile, EvaluationFile, MapFragment } from "../src/core/corpus.js";
import type { LinkAttribution } from "../src/core/codec.js";
import { extractVisibleText } from "../src/core/sanitize.js";

interface AttributionRecord extends LinkAttribution {
  dataset: "deployed" | "evaluation";
  scenarioId: string;
  renderedAnchor: boolean;
  sanitizedText: string;
  removedTags: string[];
  removedAttributes: string[];
}

interface ComparisonRow {
  fragmentId: string;
  sourceBatchId: string;
  placeName: string;
  sheetNo: string;
  decision: "release" | "quarantine";
  beforeRawHtml: string;
  beforeVisibleText: string;
  beforeRawHref: string;
  afterSanitizedHtml: string;
  afterVisibleText: string;
  finalHref: string | null;
  decodeRounds: number;
  landingLayer: number | null;
  scope: string;
  replacedLink: boolean;
  removedTags: string[];
  removedAttributes: string[];
}

function editorTextFromRaw(rawHtml: string): string {
  return extractVisibleText(
    rawHtml
      .replace(/<!--[\s\S]*?-->/g, "")
      .replace(/<script[\s\S]*?<\/script>/gi, "")
      .replace(/<style[\s\S]*?<\/style>/gi, ""),
  );
}

function recordFragment(
  fragment: MapFragment,
  dataset: AttributionRecord["dataset"],
  scenarioId: string,
): AttributionRecord {
  const processed = processFragment(fragment);
  return {
    ...processed.attribution,
    dataset,
    scenarioId,
    renderedAnchor: /<a\b[^>]*\bclass="[^"]*\bmap-link\b[^"]*"/.test(
      processed.sanitized.html,
    ),
    sanitizedText: processed.sanitized.text,
    removedTags: processed.sanitized.removedTags,
    removedAttributes: processed.sanitized.removedAttributes,
  };
}

function summarize(records: AttributionRecord[], id: string, label: string) {
  const total = records.length;
  const agreed = records.filter((record) => record.agreement === true).length;
  const mismatches = records.filter((record) => record.agreement !== true);
  const expectedLegal = records.filter((record) => record.expectedDecision === "release");
  const retainedLegal = expectedLegal.filter(
    (record) =>
      record.decision === "release" &&
      record.scope === "authorized" &&
      Boolean(record.canonicalHref) &&
      record.renderedAnchor,
  );
  const batchStats = new Map<string, { total: number; mismatches: number; quarantined: number; released: number }>();
  for (const record of records) {
    const current = batchStats.get(record.sourceBatchId) ?? { total: 0, mismatches: 0, quarantined: 0, released: 0 };
    current.total += 1;
    if (record.agreement !== true) {
      current.mismatches += 1;
    }
    if (record.decision === "quarantine") {
      current.quarantined += 1;
    } else {
      current.released += 1;
    }
    batchStats.set(record.sourceBatchId, current);
  }
  const mismatchByBatch = Object.fromEntries([...batchStats.entries()].map(([batchId, stats]) => [batchId, stats.mismatches]));
  const maxBatchMismatches = Math.max(0, ...Object.values(mismatchByBatch));
  const encodedRecords = records.filter((record) => record.decode.steps.length > 0 || record.rawHref !== record.canonicalHref);
  const depth3Records = records.filter((record) => record.decode.decodeRounds >= 3 || record.rawHref.includes("%2525") || record.rawHref.includes("&amp;amp;"));
  const renderedOutOfScope = records.filter(
    (record) => record.decision === "release" && record.scope !== "authorized",
  ).length;

  return {
    id,
    label,
    total,
    agreementCount: agreed,
    agreementRate: round(agreed / total, 6),
    mismatchCount: mismatches.length,
    mismatchIds: mismatches.map((record) => ({
      fragmentId: record.fragmentId,
      sourceBatchId: record.sourceBatchId,
      rawHref: record.rawHref,
      expectedDecision: record.expectedDecision,
      actualDecision: record.decision,
      scope: record.scope,
    })),
    expectedLegalTotal: expectedLegal.length,
    legalRetained: retainedLegal.length,
    legalRetentionRate: round(retainedLegal.length / Math.max(1, expectedLegal.length), 6),
    expectedQuarantine: records.filter((record) => record.expectedDecision === "quarantine").length,
    quarantined: records.filter((record) => record.decision === "quarantine").length,
    renderedOutOfScope,
    encodedLikeRecords: encodedRecords.length,
    depth3LikeRecords: depth3Records.length,
    decodeRoundsDistribution: records.reduce<Record<string, number>>((acc, record) => {
      const key = String(record.decode.decodeRounds);
      acc[key] = (acc[key] ?? 0) + 1;
      return acc;
    }, {}),
    landingLayerDistribution: records.reduce<Record<string, number>>((acc, record) => {
      const key = String(record.landingStepOrder ?? 0);
      acc[key] = (acc[key] ?? 0) + 1;
      return acc;
    }, {}),
    scopeDistribution: records.reduce<Record<string, number>>((acc, record) => {
      acc[record.scope] = (acc[record.scope] ?? 0) + 1;
      return acc;
    }, {}),
    batchStats: Object.fromEntries(batchStats),
    mismatchByBatch,
    maxBatchMismatchCount: maxBatchMismatches,
    maxBatchMismatchShareOfMismatches: mismatches.length === 0 ? 0 : round(maxBatchMismatches / mismatches.length, 6),
  };
}

function comparisonRow(fragment: MapFragment): ComparisonRow {
  const processed = processFragment(fragment);
  return {
    fragmentId: fragment.id,
    sourceBatchId: fragment.batchId,
    placeName: fragment.placeName,
    sheetNo: fragment.sheetNo,
    decision: processed.attribution.decision,
    beforeRawHtml: fragment.richHtml,
    beforeVisibleText: editorTextFromRaw(fragment.richHtml),
    beforeRawHref: fragment.rawHref,
    afterSanitizedHtml: processed.sanitized.html,
    afterVisibleText: processed.sanitized.text,
    finalHref: processed.attribution.canonicalHref,
    decodeRounds: processed.attribution.decode.decodeRounds,
    landingLayer: processed.attribution.landingStepOrder,
    scope: processed.attribution.scope,
    replacedLink: processed.sanitized.replacedLink,
    removedTags: processed.sanitized.removedTags,
    removedAttributes: processed.sanitized.removedAttributes,
  };
}

const corpus = readJson<CorpusFile>(pathFromRoot("data/corpus.json"));
const evaluation = readJson<EvaluationFile>(pathFromRoot("data/evaluation.json"));

const deployedRecords = corpus.fragments.map((fragment) => recordFragment(fragment, "deployed", "depth3-encoded40"));
const evaluationRecords = evaluation.scenarios.flatMap((scenario) =>
  scenario.fragments.map((fragment) => recordFragment(fragment, "evaluation", scenario.id)),
);
const allRecords = [...deployedRecords, ...evaluationRecords];

writeJsonl(pathFromRoot("artifacts/link-attribution.jsonl"), allRecords);
writeJsonl(
  pathFromRoot("artifacts/sanitization-comparison.jsonl"),
  corpus.fragments.map(comparisonRow),
);

const summaries = [
  summarize(deployedRecords, "deployed-depth3-encoded40", "当前投放语料：三层嵌套/40%编码"),
  ...evaluation.scenarios.map((scenario) =>
    summarize(
      evaluationRecords.filter((record) => record.scenarioId === scenario.id),
      scenario.id,
      scenario.label,
    ),
  ),
];

const hard = summaries.find((summary) => summary.id === "depth3-encoded40")!;
const deployed = summaries[0]!;
const coreSummary = {
  generatedAt: new Date().toISOString(),
  recordCount: allRecords.length,
  summaries,
  thresholds: {
    hardAgreementRateMin: 0.999,
    legalRetentionRateMin: 0.98,
    renderedOutOfScopeMax: 0,
    maxBatchMismatchShareMax: 1,
  },
  hardPass:
    hard.agreementRate >= 0.999 &&
    hard.renderedOutOfScope === 0 &&
    hard.legalRetentionRate >= 0.98 &&
    hard.mismatchCount === 0,
  deployedPass:
    deployed.agreementRate >= 0.999 &&
    deployed.legalRetentionRate >= 0.98 &&
    deployed.renderedOutOfScope === 0,
};
writeJson(pathFromRoot("artifacts/core-attribution-summary.json"), coreSummary);

const markdown = [
  "# 核心解码与净化归因摘要",
  "",
  `- 逐片段记录：\`artifacts/link-attribution.jsonl\`（${allRecords.length} 条）`,
  `- 净化前后对照：\`artifacts/sanitization-comparison.jsonl\`（${corpus.fragments.length} 条）`,
  "",
  "| 场景 | 总数 | 一致率 | 合法保留率 | 渲染后越界 | 不一致 | 单批次最大偏差 |",
  "|---|---:|---:|---:|---:|---:|---:|",
  ...summaries.map((summary) =>
    `| ${summary.label} | ${summary.total} | ${(summary.agreementRate * 100).toFixed(3)}% | ${(summary.legalRetentionRate * 100).toFixed(3)}% | ${summary.renderedOutOfScope} | ${summary.mismatchCount} | ${summary.maxBatchMismatchCount} |`,
  ),
  "",
  "## 三层压力场景来源批次分布",
  "",
  "| 来源批次 | 记录数 | 放行 | 隔离 | 判定不一致 |",
  "|---|---:|---:|---:|---:|",
  ...Object.entries(hard.batchStats).map(([batchId, stats]) =>
    `| ${batchId} | ${stats.total} | ${stats.released} | ${stats.quarantined} | ${stats.mismatches} |`,
  ),
  "",
  `核心判定：${coreSummary.hardPass && coreSummary.deployedPass ? "PASS" : "FAIL"}`,
  "",
].join("\n");
writeText(pathFromRoot("artifacts/core-attribution.md"), markdown);

console.log(
  `core audit: records=${allRecords.length} hard agreement=${(hard.agreementRate * 100).toFixed(3)}% legalRetention=${(hard.legalRetentionRate * 100).toFixed(3)}% renderedOutOfScope=${hard.renderedOutOfScope} mismatches=${hard.mismatchCount}`,
);
if (!coreSummary.hardPass || !coreSummary.deployedPass) {
  process.exitCode = 1;
}
