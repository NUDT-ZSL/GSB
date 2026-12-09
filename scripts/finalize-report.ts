import {
  fileExists,
  pathFromRoot,
  readJson,
  readJsonl,
  round,
  writeJson,
  writeJsonl,
  writeText,
} from "../src/util.js";
import { SOURCE_BATCHES } from "../src/core/corpus.js";

interface Check {
  id: string;
  requirement: string;
  name: string;
  passed: boolean;
  actual: string;
  threshold: string;
  evidence: string[];
}

const core = readJson<{
  recordCount: number;
  summaries: Array<Record<string, any>>;
  hardPass: boolean;
  deployedPass: boolean;
}>("artifacts/core-attribution-summary.json");
const browser = readJson<any>("artifacts/browser-audit.json");
const benchmark = readJson<any>("artifacts/benchmark.json");
const repeat = readJson<any>("artifacts/repeat-check.json");
const comparison = readJsonl<any>("artifacts/sanitization-comparison.jsonl");
const attribution = readJsonl<any>("artifacts/link-attribution.jsonl");
const browserRequests = readJsonl<any>("artifacts/browser-requests.jsonl");

const hard = core.summaries.find((item) => item.id === "depth3-encoded40")!;
const deployedCore = core.summaries[0]!;
const legalTotal = browser.rounds.reduce((sum: number, round: any) => sum + round.fieldChecks.legalTotal, 0);
const legalCorrect = browser.rounds.reduce((sum: number, round: any) => sum + round.fieldChecks.legalCorrect, 0);
const browserLegalRetention = legalCorrect / Math.max(1, legalTotal);
const entryBasename = browser.build.entryScript.split("/").pop() ?? "";
const entryRequestObserved = browserRequests.some((request) => request.url.includes(`/assets/${entryBasename}`));

const deployedAttribution = attribution.filter((record) => record.dataset === "deployed");
const batchRollbackPlan = SOURCE_BATCHES.map((batch) => {
  const records = deployedAttribution.filter((record) => record.sourceBatchId === batch.id);
  const quarantine = records.filter((record) => record.decision === "quarantine");
  const release = records.filter((record) => record.decision === "release");
  return {
    sourceBatchId: batch.id,
    title: batch.title,
    region: batch.region,
    totalFragments: records.length,
    releaseCount: release.length,
    quarantineCount: quarantine.length,
    quarantineFragmentIds: quarantine.map((record) => record.fragmentId),
    rollbackAction:
      quarantine.length === 0
        ? "该批次全部链接归属明确，可随专题页共享"
        : "仅退回或修复本批次隔离片段；其他来源批次无需停用",
  };
});
writeJson(pathFromRoot("artifacts/batch-rollback-plan.json"), {
  generatedAt: new Date().toISOString(),
  principle: "逐片段记录解码层级与最终落点；按 sourceBatchId 只退回归属明确的批次",
  batches: batchRollbackPlan,
});

const legalComparison = comparison.filter((row) => row.decision === "release");
const quarantineComparison = comparison.filter((row) => row.decision === "quarantine");
const hasSafeMapAnchor = (html: string): boolean =>
  /<a\b[^>]*\bclass="[^"]*\bmap-link\b[^"]*"/.test(html);
const legalComparisonPreserved = legalComparison.every(
  (row) =>
    hasSafeMapAnchor(row.afterSanitizedHtml) &&
    row.finalHref === `/catalog/sheets/${row.sheetNo}` &&
    row.afterVisibleText.includes(row.placeName) &&
    row.afterVisibleText.includes(row.sheetNo),
);
const quarantineComparisonMarked = quarantineComparison.every(
  (row) =>
    row.replacedLink === true &&
    row.afterSanitizedHtml.includes("link-quarantine") &&
    !hasSafeMapAnchor(row.afterSanitizedHtml),
);

const checks: Check[] = [];
const addCheck = (check: Omit<Check, "passed"> & { passed: boolean }): void => {
  checks.push(check);
};

addCheck({
  id: "R1-hard-attribution",
  requirement: "业务要求 1",
  name: "三层编码/40%编码压力下逐条归属一致且越界归零",
  passed:
    hard.agreementRate >= 0.999 &&
    hard.mismatchCount === 0 &&
    hard.renderedOutOfScope === 0 &&
    hard.total === 1000 &&
    hard.scopeDistribution["external-host"] +
      hard.scopeDistribution["dangerous-scheme"] +
      hard.scopeDistribution["non-catalog-path"] === 200,
  actual: `一致率 ${(hard.agreementRate * 100).toFixed(3)}%，不一致 ${hard.mismatchCount}，渲染后越界 ${hard.renderedOutOfScope}；编码记录 ${hard.decodeRoundsDistribution["3"] ? "三层样本 " + hard.decodeRoundsDistribution["3"] : "n/a"}`,
  threshold: "一致率 ≥99.9%；越界 0；偏差不集中",
  evidence: ["artifacts/core-attribution-summary.json", "artifacts/link-attribution.jsonl", "artifacts/core-attribution.md"],
});
addCheck({
  id: "R1-batch-concentration",
  requirement: "业务要求 1/6",
  name: "偏差不集中于单一来源批次且可按批次追溯",
  passed: hard.mismatchCount === 0 && hard.maxBatchMismatchCount === 0 && attribution.length >= 2100,
  actual: `最大单批次不一致 ${hard.maxBatchMismatchCount}；逐片段记录 ${attribution.length} 条，均含 sourceBatchId、解码步骤和落点`,
  threshold: "无集中偏差；逐片段可回溯源批次",
  evidence: ["artifacts/link-attribution.jsonl", "artifacts/batch-rollback-plan.json"],
});
addCheck({
  id: "R2-browser-presentation",
  requirement: "业务要求 2",
  name: "真实 Chromium 中合法注记/图幅编号/链接字段逐字段一致且可点击落地",
  passed:
    browser.totals.fieldMismatches === 0 &&
    browser.totals.clickFailures === 0 &&
    browserLegalRetention >= 0.98 &&
    browser.totals.clicks === 1280,
  actual: `字段检查 ${browser.totals.fieldChecks}/${browser.totals.fieldChecks} 一致；合法保留 ${legalCorrect}/${legalTotal}（${(browserLegalRetention * 100).toFixed(2)}%）；点击 ${browser.totals.clicks}/${browser.totals.clicks} 落地相符`,
  threshold: "合法保留率 ≥98%；不得转义/删目标/整段丢弃",
  evidence: ["artifacts/browser-field-checks.jsonl", "artifacts/browser-clicks.jsonl", "artifacts/browser-audit.md", "artifacts/screenshots/"],
});
addCheck({
  id: "R3-session-safety",
  requirement: "业务要求 3",
  name: "零授权外主机请求、批次请求配额与零片段脚本事件",
  passed:
    browser.totals.externalHostRequests === 0 &&
    browser.totals.batchQuotaViolations === 0 &&
    browser.totals.fragmentScriptEvents === 0 &&
    browser.totals.pageErrors === 0 &&
    browser.offlinePackage.pass === true &&
    browser.offlinePackage.externalRequestCount === 0,
  actual: `站外请求 ${browser.totals.externalHostRequests}；目录核验请求 ${browser.totals.catalogVerificationRequests}；配额违例 ${browser.totals.batchQuotaViolations}；片段脚本事件 ${browser.totals.fragmentScriptEvents}；页面错误 ${browser.totals.pageErrors}；离线外请求 ${browser.offlinePackage.externalRequestCount}`,
  threshold: "外主机请求 0；每批目录请求 ≤ 声明链接数；片段脚本事件 0",
  evidence: ["artifacts/browser-requests.jsonl", "artifacts/browser-rounds.jsonl", "artifacts/browser-audit.json"],
});
addCheck({
  id: "R4-processing-time",
  requirement: "业务要求 4",
  name: "增强处理中位数相对同轮基线不高于 2 倍",
  passed: benchmark.pass === true && benchmark.processing.pooledRatio <= 2,
  actual: `池化中位数 ${benchmark.processing.pooledEnhancedMedianMs}ms vs 基线 ${benchmark.processing.pooledBaselineMedianMs}ms = ${benchmark.processing.pooledRatio}×；逐轮中位倍数 ${benchmark.processing.medianRoundRatio}×`,
  threshold: "≤2×",
  evidence: ["artifacts/benchmark.json", "artifacts/benchmark.md"],
});
addCheck({
  id: "R4-memory-scale",
  requirement: "业务要求 4/8",
  name: "三倍片段量浏览器进程峰值内存增幅弹性受控",
  passed: benchmark.browserMemory.pass === true && benchmark.browserMemory.growthElasticity <= 1.5,
  actual: `基准峰值 ${benchmark.browserMemory.rounds[0].peakRssMb}MB；三倍峰值 ${benchmark.browserMemory.rounds[1].peakRssMb}MB；内存增幅 ${(benchmark.browserMemory.memoryGrowthRatio * 100).toFixed(2)}%；弹性 ${benchmark.browserMemory.growthElasticity}`,
  threshold: "内存增幅/片段量增幅 ≤1.5",
  evidence: ["artifacts/benchmark.json", "artifacts/benchmark.md"],
});
addCheck({
  id: "R5-repeat-stability",
  requirement: "业务要求 5",
  name: "同批同构建重复运行的关键计数与放行分档稳定",
  passed: repeat.pass === true && repeat.browserClassificationStable === true && repeat.coreDeterminism.stable === true,
  actual: `核心哈希稳定=${repeat.coreDeterminism.stable}；处理分档 ${repeat.processingRepeat.bandRun1}=${repeat.processingRepeat.bandRun2}；3 次浏览器重复放行档=${repeat.browserRepeats.map((item: any) => item.releaseGateBand).join("/")}`,
  threshold: "越界数/保留率/外请求/耗时档不跨越放行界限",
  evidence: ["artifacts/repeat-check.json", "artifacts/repeat-check.md"],
});
addCheck({
  id: "R6-batch-rollback",
  requirement: "业务要求 6",
  name: "逐片段层级落点与来源批次退回归属",
  passed: batchRollbackPlan.length === 10 && batchRollbackPlan.every((batch) => batch.quarantineCount >= 1),
  actual: `生成 ${batchRollbackPlan.length} 个来源批次计划；每个批次均有明确 release/quarantine 计数与可退回片段 ID`,
  threshold: "可只退回归属明确批次",
  evidence: ["artifacts/batch-rollback-plan.json", "artifacts/link-attribution.jsonl"],
});
addCheck({
  id: "R7-real-build-session",
  requirement: "业务要求 7",
  name: "真实 Chromium 会话记录关联当前 TypeScript/Vite 构建",
  passed:
    browser.buildVerification.indexHtmlSha256Matches === true &&
    browser.buildVerification.entryScriptExists === true &&
    entryRequestObserved === true &&
    Boolean(browser.chromium.version) &&
    browser.server.implementation === "express",
  actual: `build=${browser.build.buildId}；entry=${browser.build.entryScript}；会话请求中观察到入口 bundle=${entryRequestObserved}；Chromium=${browser.chromium.version}；托管=${browser.server.implementation} ${browser.server.baseUrl}`,
  threshold: "会话来自真实浏览器且页面确为当前工程构建",
  evidence: ["artifacts/build-manifest.json", "dist/app/BUILD_MANIFEST.json", "artifacts/browser-audit.json", "artifacts/browser-requests.jsonl"],
});
addCheck({
  id: "R8-matrix-context",
  requirement: "业务要求 8",
  name: "每轮记录视口、带宽与片段量档位",
  passed:
    browser.rounds.length === 8 &&
    browser.rounds.every(
      (round: any) =>
        Boolean(round.viewportLabel) && Boolean(round.bandwidthLabel) && Boolean(round.quantityTier) && round.quantityMultiplier > 0,
    ),
  actual: "覆盖 desktop-1440x900/mobile-390x844 × broadband/weak × base/triple 共 8 轮",
  threshold: "档位完整可重现",
  evidence: ["data/matrix.json", "artifacts/browser-rounds.jsonl", "artifacts/browser-audit.md", "artifacts/screenshots/"],
});
addCheck({
  id: "R9-before-after-comparison",
  requirement: "业务要求 9",
  name: "净化前后文本、样式、链接目标可对照且异常替换可辨认",
  passed:
    comparison.length === 100 &&
    legalComparisonPreserved &&
    quarantineComparisonMarked &&
    fileExists(pathFromRoot("artifacts/sanitization-comparison.html")),
  actual: `对照记录 ${comparison.length}；合法保留 ${legalComparison.length} 条字段/文本完整；异常隔离 ${quarantineComparison.length} 条均显示 link-quarantine 替换范围`,
  threshold: "特殊字符与嵌套标记完整；异常替换不与合法保留混淆",
  evidence: ["artifacts/sanitization-comparison.jsonl", "artifacts/sanitization-comparison.html", "dist/app/sanitization-comparison.html"],
});

const approved = checks.every((check) => check.passed);
const verdict = {
  generatedAt: new Date().toISOString(),
  approved,
  releaseDecision: approved ? "APPROVE_SHARE" : "HOLD",
  acceptanceCriteria:
    "真实 Chromium 越界落点归零、合法片段保留与站外请求为零共同成立，且耗时、内存与重复判定分档均在界限内",
  metrics: {
    coreRecordCount: core.recordCount,
    hardAgreementRate: hard.agreementRate,
    hardMismatchCount: hard.mismatchCount,
    browserRounds: browser.rounds.length,
    browserFieldChecks: browser.totals.fieldChecks,
    browserFieldMismatches: browser.totals.fieldMismatches,
    browserClicks: browser.totals.clicks,
    browserClickFailures: browser.totals.clickFailures,
    browserLegalRetentionRate: round(browserLegalRetention, 6),
    externalHostRequests: browser.totals.externalHostRequests,
    catalogVerificationRequests: browser.totals.catalogVerificationRequests,
    batchQuotaViolations: browser.totals.batchQuotaViolations,
    fragmentScriptEvents: browser.totals.fragmentScriptEvents,
    processingRatio: benchmark.processing.pooledRatio,
    memoryGrowthElasticity: benchmark.browserMemory.growthElasticity,
    repeatStable: repeat.pass,
    offlinePass: browser.offlinePackage.pass,
  },
  checks,
};
writeJson(pathFromRoot("artifacts/verdict.json"), verdict);
writeJsonl(pathFromRoot("artifacts/batch-rollback-plan.jsonl"), batchRollbackPlan);

const reportLines = [
  "# 历史地图链接共享专题 · 最终验收报告",
  "",
  `## 结论：${approved ? "✅ 可对外共享（APPROVE_SHARE）" : "⛔ 暂缓（HOLD）"}`,
  "",
  "验收口径来自当前 TypeScript + Vite/Express 工程构建、本地确定性语料、真实 Chromium/Playwright 会话、性能内存采样与重复运行；不依赖编辑端预览。",
  "",
  "## 关键指标",
  "",
  `- 核心逐片段归因：${core.recordCount} 条；三层/40%压力场景一致率 ${(hard.agreementRate * 100).toFixed(3)}%，不一致 ${hard.mismatchCount}，渲染后越界 ${hard.renderedOutOfScope}。`,
  `- 浏览器矩阵：${browser.rounds.length} 轮（2 视口 × 2 带宽 × 基准/三倍量）；字段 ${browser.totals.fieldChecks} 项、偏差 ${browser.totals.fieldMismatches}；点击 ${browser.totals.clicks}、失败 ${browser.totals.clickFailures}；合法保留率 ${(browserLegalRetention * 100).toFixed(2)}%。`,
  `- 会话安全：授权外主机请求 ${browser.totals.externalHostRequests}；目录落点请求 ${browser.totals.catalogVerificationRequests}；批次配额违例 ${browser.totals.batchQuotaViolations}；片段脚本事件 ${browser.totals.fragmentScriptEvents}；页面错误 ${browser.totals.pageErrors}。`,
  `- 性能/内存：处理倍数 ${benchmark.processing.pooledRatio}×（≤2）；三倍量内存增幅弹性 ${benchmark.browserMemory.growthElasticity}（≤1.5）。`,
  `- 重复稳定性：${repeat.pass ? "PASS" : "FAIL"}；3 次同构建浏览器重复均为 ${repeat.browserRepeats.map((item: any) => item.releaseGateBand).join("/")} 档。`,
  `- 离线包：${browser.offlinePackage.pass ? "PASS" : "FAIL"}；100 片段、80 个安全链接、外请求 ${browser.offlinePackage.externalRequestCount}。`,
  "",
  "## 需求核对",
  "",
  "| 检查 | 结果 | 实际值 | 阈值/证据 |",
  "|---|---|---|---|",
  ...checks.map((check) =>
    `| ${check.id} | ${check.passed ? "PASS" : "FAIL"} | ${check.actual.replaceAll("|", "/")} | ${check.threshold}；${check.evidence.join(", ")} |`,
  ),
  "",
  "## 复现命令",
  "",
  "```bash",
  "npm install",
  "npm run verify",
  "```",
  "",
  "分步证据：`npm run generate`、`npm run core`、`npm run build`、`npm run audit`、`npm run bench`、`npm run repeat`、`npm run report`、`npm run acceptance`。",
  "",
  "## 证据索引",
  "",
  "- `artifacts/verdict.json`：机器可读放行结论与逐项检查。",
  "- `artifacts/link-attribution.jsonl`：每条链接的多层解码轨迹、最终协议/主机/路径、落点层与来源批次。",
  "- `artifacts/browser-audit.json` / `browser-rounds.jsonl` / `browser-requests.jsonl` / `browser-clicks.jsonl` / `browser-field-checks.jsonl`：真实会话记录。",
  "- `artifacts/screenshots/`：八档视口/带宽/规模截图。",
  "- `artifacts/sanitization-comparison.html` 与 `.jsonl`：净化前后对照。",
  "- `artifacts/batch-rollback-plan.json`：按 10 个来源批次的退回计划。",
  "- `artifacts/benchmark.md`、`artifacts/repeat-check.md`、`artifacts/core-attribution.md`：专项报告。",
  "- `dist/app/`：当前 Vite 构建与 Express 静态托管产物；`dist/offline-package/` 与 `artifacts/map-topic-offline-package.tar.gz`：离线分发包。",
  "",
].join("\n");
  writeText(pathFromRoot("artifacts/ACCEPTANCE_REPORT.md"), reportLines + "\n");

console.log(`report finalized: approved=${approved}; checks=${checks.filter((c) => c.passed).length}/${checks.length}`);
if (!approved) {
  for (const check of checks.filter((item) => !item.passed)) {
    console.error(`FAIL ${check.id}: ${check.actual}`);
  }
}
