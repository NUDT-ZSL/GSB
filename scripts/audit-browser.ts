import { resolve } from "node:path";
import { startArchiveServer } from "../src/server/archive-server.js";
import { launchChromium } from "../src/core/browser.js";
import {
  auditOfflinePackage,
  auditRound,
  setAuditCorpus,
  type ClickRecord,
  type FieldCheckRecord,
  type RequestRecord,
  type RoundResult,
} from "../src/core/browser-audit.js";
import { MATRIX_PROFILES, type CorpusFile } from "../src/core/corpus.js";
import {
  ensureDir,
  nowIso,
  pathFromRoot,
  readJson,
  round,
  sha256File,
  writeJson,
  writeJsonl,
  writeText,
} from "../src/util.js";

const corpus = readJson<CorpusFile>(pathFromRoot("data/corpus.json"));
const buildManifest = readJson<{
  buildId: string;
  sourceHash: string;
  entryScript: string;
  entryCss: string;
  indexHtmlSha256: string;
}>(pathFromRoot("dist/app/BUILD_MANIFEST.json"));
setAuditCorpus(corpus.fragments);

const artifactsDir = pathFromRoot("artifacts");
const screenshotDir = resolve(artifactsDir, "screenshots");
ensureDir(screenshotDir);

const server = await startArchiveServer();
const launched = await launchChromium();
const startedAt = nowIso();
const rounds: RoundResult[] = [];
const fieldChecks: FieldCheckRecord[] = [];
const clicks: ClickRecord[] = [];
const requests: RequestRecord[] = [];
let offlineCheck = null;

try {
  console.log(`server=${server.baseUrl} chromium=${launched.version} executable=${launched.executablePath}`);
  for (const profile of MATRIX_PROFILES) {
    console.log(`[audit] round ${profile.id} start`);
    const outcome = await auditRound({
      baseUrl: server.baseUrl,
      browser: launched.browser,
      profile,
      screenshotDir,
      rootPid: launched.rootPid,
    });
    rounds.push(outcome.result);
    fieldChecks.push(...outcome.fieldChecks);
    clicks.push(...outcome.clicks);
    requests.push(...outcome.requests);
    console.log(
      `[audit] ${profile.id} pass=${outcome.result.pass} fragments=${outcome.result.renderedFragmentCount}/${outcome.result.expectedFragmentCount} fields=${outcome.result.fieldChecks.passed}/${outcome.result.fieldChecks.total} clicks=${outcome.result.clicks.ok}/${outcome.result.clicks.total} external=${outcome.result.requests.externalHostCount} catalog=${outcome.result.requests.catalogCount} peakRss=${outcome.result.memory.peakRssMb}MB`,
    );
    if (!outcome.result.pass) {
      console.error(outcome.result.failures.join("\n"));
    }
  }
  offlineCheck = await auditOfflinePackage(launched.browser);
  console.log(`[audit] offline pass=${offlineCheck.pass} anchors=${offlineCheck.anchorCount} external=${offlineCheck.externalRequestCount}`);
} finally {
  await launched.browser.close().catch(() => undefined);
  await server.close().catch(() => undefined);
}

const totalExternal = rounds.reduce((sum, item) => sum + item.requests.externalHostCount, 0) + (offlineCheck?.externalRequestCount ?? 0);
const totalClickFailed = rounds.reduce((sum, item) => sum + item.clicks.failed, 0);
const totalFieldMismatches = rounds.reduce((sum, item) => sum + (item.fieldChecks.total - item.fieldChecks.passed), 0);
const quotaViolations = rounds.flatMap((item) => item.batchQuotaViolations);
const fragmentScriptEvents = rounds.reduce((sum, item) => sum + item.scripts.fragmentTriggeredCount, 0);
const pageErrors = rounds.flatMap((item) => item.pageErrors);
const allPass =
  rounds.length === MATRIX_PROFILES.length &&
  rounds.every((item) => item.pass) &&
  offlineCheck?.pass === true &&
  totalExternal === 0 &&
  totalClickFailed === 0 &&
  totalFieldMismatches === 0 &&
  quotaViolations.length === 0 &&
  fragmentScriptEvents === 0 &&
  pageErrors.length === 0;

writeJsonl(pathFromRoot("artifacts/browser-rounds.jsonl"), rounds);
writeJsonl(pathFromRoot("artifacts/browser-field-checks.jsonl"), fieldChecks);
writeJsonl(pathFromRoot("artifacts/browser-clicks.jsonl"), clicks);
writeJsonl(pathFromRoot("artifacts/browser-requests.jsonl"), requests);

const session = {
  schemaVersion: 1,
  runId: `browser-audit-${new Date().toISOString().replaceAll(":", "-")}`,
  startedAt,
  finishedAt: nowIso(),
  projectRoot: pathFromRoot("."),
  build: buildManifest,
  buildVerification: {
    manifestExists: true,
    indexHtmlSha256Matches: sha256File(pathFromRoot("dist/app/index.html")) === buildManifest.indexHtmlSha256,
    entryScriptExists: Boolean(buildManifest.entryScript && sha256File(pathFromRoot("dist/app", buildManifest.entryScript.replace(/^\//, ""))) !== ""),
    entryScript: buildManifest.entryScript,
    entryCss: buildManifest.entryCss,
  },
  server: {
    implementation: "express",
    baseUrl: `http://127.0.0.1:${server.port}`,
    staticRoot: pathFromRoot("dist/app"),
  },
  chromium: {
    version: launched.version,
    executablePath: launched.executablePath,
    librariesPath: launched.librariesPath,
    driver: "playwright",
    mode: "headless",
  },
  matrixProfileCount: MATRIX_PROFILES.length,
  totals: {
    rounds: rounds.length,
    fragmentsRenderedChecks: rounds.reduce((sum, item) => sum + item.renderedFragmentCount, 0),
    fieldChecks: fieldChecks.length,
    fieldMismatches: totalFieldMismatches,
    clicks: clicks.length,
    clickFailures: totalClickFailed,
    requests: requests.length,
    externalHostRequests: totalExternal,
    catalogVerificationRequests: rounds.reduce((sum, item) => sum + item.requests.catalogCount, 0),
    batchQuotaViolations: quotaViolations.length,
    fragmentScriptEvents,
    pageErrors: pageErrors.length,
    screenshots: rounds.map((item) => item.screenshotPath),
  },
  offlinePackage: offlineCheck,
  rounds,
  pass: allPass,
};
writeJson(pathFromRoot("artifacts/browser-audit.json"), session);

const markdown = [
  "# 真实 Chromium 投放会话审计",
  "",
  `- 结论：**${allPass ? "PASS：可对外共享" : "FAIL：禁止放行"}**`,
  `- 构建：\`${buildManifest.buildId}\` / source \`${buildManifest.sourceHash.slice(0, 16)}\``,
  `- 入口 bundle：\`${buildManifest.entryScript}\`；CSS：\`${buildManifest.entryCss}\``,
  `- Chromium：${launched.version}（\`${launched.executablePath}\`）`,
  `- Express 会话：\`${session.server.baseUrl}\`，静态根 \`dist/app\``,
  `- 会话记录：\`artifacts/browser-audit.json\`、\`browser-requests.jsonl\`、\`browser-clicks.jsonl\`、\`browser-field-checks.jsonl\``,
  `- 截图：\`artifacts/screenshots/*.png\``,
  `- 汇总：字段不一致 ${totalFieldMismatches}；点击失败 ${totalClickFailed}；授权外请求 ${totalExternal}；批次配额违例 ${quotaViolations.length}；片段脚本事件 ${fragmentScriptEvents}；页面错误 ${pageErrors.length}`,
  `- 离线包：${offlineCheck?.pass ? "PASS" : "FAIL"}（片段 ${offlineCheck?.fragmentCount}，安全链接 ${offlineCheck?.anchorCount}，外请求 ${offlineCheck?.externalRequestCount}）`,
  "",
  "## 矩阵逐轮结果",
  "",
  "| 轮次 | 视口 | 带宽 | 片段量 | 渲染 | 字段一致 | 合法保留 | 点击落地 | 站外请求 | 目录请求 | 批次配额 | 脚本事件 | 峰值RSS | 结果 |",
  "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
  ...rounds.map((item) =>
    `| ${item.profileId} | ${item.viewportLabel} | ${item.bandwidthLabel} | ${item.quantityTier}×${item.quantityMultiplier} | ${item.renderedFragmentCount}/${item.expectedFragmentCount} | ${item.fieldChecks.passed}/${item.fieldChecks.total} | ${(item.fieldChecks.legalRetentionRate * 100).toFixed(2)}% (${item.fieldChecks.legalCorrect}/${item.fieldChecks.legalTotal}) | ${item.clicks.ok}/${item.clicks.total} | ${item.requests.externalHostCount} | ${item.requests.catalogCount} | ${item.batchQuotaViolations.length} | ${item.scripts.fragmentTriggeredCount} | ${round(item.memory.peakRssMb, 1)}MB | ${item.pass ? "PASS" : "FAIL"} |`,
  ),
  "",
  "## 批次请求配额",
  "",
  ...rounds.map((item) =>
    [
      `### ${item.profileId}`,
      "",
      "| 来源批次 | 声明链接数 | 落点核验目录请求数 | 配额 |",
      "|---|---:|---:|---|",
      ...Object.keys(item.declaredLinksByBatch).sort().map((batchId) => {
        const declared = item.declaredLinksByBatch[batchId] ?? 0;
        const used = item.catalogRequestsByBatch[batchId] ?? 0;
        return `| ${batchId} | ${declared} | ${used} | ${used <= declared ? "OK" : "VIOLATION"} |`;
      }),
      "",
    ].join("\n"),
  ),
  "## 失败明细",
  "",
  ...(rounds.flatMap((item) => item.failures.map((failure) => `- ${item.profileId}: ${failure}`)).length
    ? rounds.flatMap((item) => item.failures.map((failure) => `- ${item.profileId}: ${failure}`))
    : ["- 无"]),
  "",
].join("\n");
writeText(pathFromRoot("artifacts/browser-audit.md"), markdown);

console.log(`browser audit written: pass=${allPass}`);
if (!allPass) {
  process.exitCode = 1;
}
