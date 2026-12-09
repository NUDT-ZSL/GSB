import { resolve } from "node:path";
import { startArchiveServer } from "../src/server/archive-server.js";
import { launchChromium } from "../src/core/browser.js";
import { auditRound, setAuditCorpus, type RoundResult } from "../src/core/browser-audit.js";
import { processBatch } from "../src/core/process.js";
import { measureProcessingBenchmark } from "../src/core/performance.js";
import { MATRIX_PROFILES, type CorpusFile } from "../src/core/corpus.js";
import {
  ensureDir,
  pathFromRoot,
  readJson,
  sha256,
  writeJson,
  writeText,
} from "../src/util.js";

const corpus = readJson<CorpusFile>(pathFromRoot("data/corpus.json"));
setAuditCorpus(corpus.fragments);
ensureDir(pathFromRoot("artifacts/screenshots-repeat"));

const stableSnapshot = (): string =>
  sha256(
    JSON.stringify(
      processBatch(corpus.fragments).map((processed) => ({
        fragmentId: processed.fragmentId,
        batchId: processed.batchId,
        decision: processed.attribution.decision,
        scope: processed.attribution.scope,
        canonicalHref: processed.attribution.canonicalHref,
        decodeRounds: processed.attribution.decode.decodeRounds,
        landingStepOrder: processed.attribution.landingStepOrder,
        replacedLink: processed.sanitized.replacedLink,
      })),
    ),
  );
const coreHashRun1 = stableSnapshot();
const coreHashRun2 = stableSnapshot();
const coreStable = coreHashRun1 === coreHashRun2;

const processingRun1 = measureProcessingBenchmark(corpus, 21);
const processingRun2 = measureProcessingBenchmark(corpus, 21);
const processingBand1 = processingRun1.pass ? "within-2x" : "over-2x";
const processingBand2 = processingRun2.pass ? "within-2x" : "over-2x";
const processingBandStable = processingBand1 === processingBand2;

const server = await startArchiveServer();
const launched = await launchChromium();
const browserRepeats: Array<{
  run: number;
  roundId: string;
  pass: boolean;
  outOfBoundsLanding: number;
  legalRetentionRate: number;
  externalRequests: number;
  clickFailures: number;
  fieldMismatches: number;
  batchQuotaViolations: number;
  fragmentScriptEvents: number;
  durationMs: number;
  releaseGateBand: "release" | "hold";
}> = [];

try {
  for (let run = 1; run <= 3; run += 1) {
    const profile = { ...MATRIX_PROFILES[0]!, id: `repeat-desktop-broadband-base-run-${run}` };
    const outcome = await auditRound({
      baseUrl: server.baseUrl,
      browser: launched.browser,
      profile,
      screenshotDir: resolve(pathFromRoot("artifacts"), "screenshots-repeat"),
      rootPid: launched.rootPid,
    });
    const result: RoundResult = outcome.result;
    const fieldMismatches = result.fieldChecks.total - result.fieldChecks.passed;
    const clickFailures = result.clicks.failed;
    const externalRequests = result.requests.externalHostCount;
    const batchQuotaViolations = result.batchQuotaViolations.length;
    const fragmentScriptEvents = result.scripts.fragmentTriggeredCount;
    const outOfBoundsLanding = externalRequests + clickFailures + fieldMismatches;
    const gatePass =
      result.pass &&
      externalRequests === 0 &&
      clickFailures === 0 &&
      fieldMismatches === 0 &&
      batchQuotaViolations === 0 &&
      fragmentScriptEvents === 0 &&
      result.fieldChecks.legalRetentionRate >= 0.98;
    browserRepeats.push({
      run,
      roundId: result.roundId,
      pass: result.pass,
      outOfBoundsLanding,
      legalRetentionRate: result.fieldChecks.legalRetentionRate,
      externalRequests,
      clickFailures,
      fieldMismatches,
      batchQuotaViolations,
      fragmentScriptEvents,
      durationMs: result.durationMs,
      releaseGateBand: gatePass ? "release" : "hold",
    });
    console.log(
      `[repeat] run=${run} gate=${gatePass ? "release" : "hold"} legal=${result.fieldChecks.legalRetentionRate} external=${externalRequests} clicks=${result.clicks.ok}/${result.clicks.total}`,
    );
  }
} finally {
  await launched.browser.close().catch(() => undefined);
  await server.close().catch(() => undefined);
}

const gateBands = new Set(browserRepeats.map((item) => item.releaseGateBand));
const keySignatures = browserRepeats.map((item) =>
  JSON.stringify([
    item.outOfBoundsLanding,
    item.legalRetentionRate,
    item.externalRequests,
    item.clickFailures,
    item.fieldMismatches,
    item.batchQuotaViolations,
    item.fragmentScriptEvents,
    item.releaseGateBand,
  ]),
);
const browserClassificationStable = new Set(keySignatures).size === 1 && gateBands.size === 1 && gateBands.has("release");
const pass = coreStable && processingBandStable && browserClassificationStable;

const report = {
  generatedAt: new Date().toISOString(),
  coreDeterminism: {
    hashRun1: coreHashRun1,
    hashRun2: coreHashRun2,
    stable: coreStable,
  },
  processingRepeat: {
    run1Ratio: processingRun1.pooledRatio,
    run2Ratio: processingRun2.pooledRatio,
    bandRun1: processingBand1,
    bandRun2: processingBand2,
    stable: processingBandStable,
  },
  browserRepeats,
  browserClassificationStable,
  pass,
};
writeJson(pathFromRoot("artifacts/repeat-check.json"), report);

const markdown = [
  "# 重复运行与放行分档稳定性",
  "",
  `- 核心逐片段判定哈希：\`${coreHashRun1.slice(0, 16)}\` / \`${coreHashRun2.slice(0, 16)}\`，稳定=${coreStable}`,
  `- 处理耗时倍数分档：${processingBand1}（${processingRun1.pooledRatio}×）→ ${processingBand2}（${processingRun2.pooledRatio}×），稳定=${processingBandStable}`,
  `- 浏览器同构建重复轮次：${browserRepeats.length}`,
  `- 越界条数、合法保留率、站外请求、点击失败、字段偏差、配额、脚本事件与放行分档逐轮一致：${browserClassificationStable ? "是" : "否"}`,
  "",
  "| 运行 | 轮次 | 越界落点 | 合法保留率 | 站外请求 | 点击失败 | 字段偏差 | 配额违例 | 片段脚本事件 | 轮耗时 ms | 放行分档 |",
  "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
  ...browserRepeats.map((item) =>
    `| ${item.run} | ${item.roundId} | ${item.outOfBoundsLanding} | ${(item.legalRetentionRate * 100).toFixed(2)}% | ${item.externalRequests} | ${item.clickFailures} | ${item.fieldMismatches} | ${item.batchQuotaViolations} | ${item.fragmentScriptEvents} | ${item.durationMs} | ${item.releaseGateBand} |`,
  ),
  "",
  `总判定：${pass ? "PASS" : "FAIL"}`,
  "",
].join("\n");
writeText(pathFromRoot("artifacts/repeat-check.md"), markdown);

if (!pass) {
  process.exitCode = 1;
}
