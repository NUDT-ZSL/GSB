import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync, statSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const artifacts = resolve(root, "artifacts");
const dist = resolve(root, "dist");
const policy = JSON.parse(readFileSync(resolve(root, "policy/evaluation-policy.json"), "utf8"));
const manifest = JSON.parse(readFileSync(resolve(dist, "build-manifest.json"), "utf8"));
const matrix = JSON.parse(readFileSync(resolve(artifacts, "poster-matrix.json"), "utf8"));
const memory = JSON.parse(readFileSync(resolve(artifacts, "poster-memory.json"), "utf8"));

const readJsonl = (name) => {
  const path = resolve(artifacts, name);
  if (!existsSync(path)) return [];
  return readFileSync(path, "utf8").trim().split("\n").filter(Boolean).map((line) => JSON.parse(line));
};

const bufferRows = readJsonl("poster-buffer-ledger.jsonl");
const drawRows = readJsonl("poster-draw-records.jsonl");
const comparisonRows = readJsonl("poster-session-comparison.jsonl");
const serverRequests = readJsonl("server-requests.jsonl");

const sha256 = (path) => createHash("sha256").update(readFileSync(path)).digest("hex");
const round = (value, digits = 3) => Number(Number(value).toFixed(digits));
const percentile = (values, ratio) => {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * ratio) - 1));
  return round(sorted[index], 3);
};
const median = (values) => percentile(values, 0.5);
const fileSize = (relativePath) => {
  const path = resolve(root, relativePath);
  return existsSync(path) ? statSync(path).size : 0;
};

const checks = [];
const addCheck = (id, requirement, title, passed, detail, evidence) => {
  checks.push({ id, requirement, title, passed: Boolean(passed), detail, evidence });
};

const caps = policy.thresholds.recordCaps;
const recordCapChecks = {
  bufferAccounts: { count: bufferRows.length, cap: caps.bufferAccounts },
  drawRecords: { count: drawRows.length, cap: caps.drawRecords },
  sessionComparisonRows: { count: comparisonRows.length, cap: caps.sessionComparisonRows },
  serverRequestEvents: { count: serverRequests.length, cap: caps.serverRequestEvents }
};
const recordsWithinCaps = Object.values(recordCapChecks).every((item) => item.count <= item.cap);

let chromiumVersion = null;
try {
  chromiumVersion = execFileSync(matrix.chromiumExecutable, ["--version"], {
    encoding: "utf8",
    env: {
      ...process.env,
      LD_LIBRARY_PATH: [resolve(root, policy.chromiumLibraryDir), process.env.LD_LIBRARY_PATH].filter(Boolean).join(":")
    }
  }).trim();
} catch (error) {
  chromiumVersion = `version probe failed: ${error.message}`;
}

const outputHashChecks = manifest.outputs.map((output) => ({
  path: output.path,
  expectedSha256: output.sha256,
  actualSha256: sha256(resolve(dist, output.path)),
  bytesMatch: output.bytes === statSync(resolve(dist, output.path)).size
}));
const allOutputHashesMatch = outputHashChecks.every((item) => item.actualSha256 === item.expectedSha256 && item.bytesMatch);
const indexHtml = readFileSync(resolve(dist, "index.html"), "utf8");
const mainOutput = manifest.outputs.find((output) => output.path === "assets/main.js");
const mainRequest = serverRequests.find((request) => request.path === "/assets/main.js" && request.status === 200);
const indexRequest = serverRequests.find((request) => request.path === "/" && request.status === 200);
const shareRequests = serverRequests.filter((request) => request.path.startsWith("/share/session-") && request.status === 200);
const externalRequests = matrix.sink?.externalRequests ?? [];
const pageErrors = matrix.sink?.pageErrors ?? [];
const consoleErrors = (matrix.sink?.consoleErrors ?? []).filter((item) => !String(item.text).includes("404"));

const correspondence = {
  generatedAt: new Date().toISOString(),
  currentBuildId: manifest.buildId,
  observedBuildId: matrix.buildId,
  sourceFingerprint: manifest.sourceFingerprint,
  observedSourceFingerprint: matrix.sourceFingerprint,
  buildCommand: "npm run build",
  typecheckCommand: "npm run typecheck",
  serveCommand: "node scripts/serve.mjs dist 4173 artifacts/server-requests.jsonl",
  auditCommand: "node scripts/audit.mjs",
  acceptanceCommand: "node scripts/acceptance.mjs",
  staticBaseUrl: matrix.baseUrl,
  chromiumExecutable: matrix.chromiumExecutable,
  chromiumVersion,
  playwrightVersion: matrix.playwrightVersion,
  manifestPath: "dist/build-manifest.json",
  serverRequestLog: "artifacts/server-requests.jsonl",
  outputHashVerification: outputHashChecks,
  evidence: {
  indexHtmlContainsBuildId: indexHtml.includes(manifest.buildId),
  mainScriptHashMatchesManifest: mainOutput ? sha256(resolve(dist, "assets/main.js")) === mainOutput.sha256 : false,
  mainScriptRequest: mainRequest ?? null,
  indexRequest: indexRequest ?? null,
  shareRequests,
  externalRequestCount: externalRequests.length,
  pageErrorCount: pageErrors.length,
  unexpectedConsoleErrorCount: consoleErrors.length
  }
};
writeFileSync(resolve(artifacts, "build-correspondence.json"), `${JSON.stringify(correspondence, null, 2)}\n`, "utf8");

addCheck(
  "R9",
  "要求9 构建产物与真实 Chromium 观测对应",
  "观测页面确由当前构建托管且来源可复现",
  manifest.buildId === matrix.buildId &&
    manifest.sourceFingerprint === matrix.sourceFingerprint &&
    allOutputHashesMatch &&
    indexHtml.includes(manifest.buildId) &&
    Boolean(mainRequest) &&
    mainRequest.bytes === mainOutput.bytes &&
    Boolean(indexRequest) &&
    shareRequests.length === 2 &&
    externalRequests.length === 0 &&
    pageErrors.length === 0 &&
    consoleErrors.length === 0 &&
    Boolean(/Chrome|Chromium/.test(chromiumVersion ?? "")),
  { buildId: manifest.buildId, chromiumVersion, outputFiles: manifest.outputs.length, requests: serverRequests.length, externalRequests },
  ["artifacts/build-correspondence.json", "artifacts/server-requests.jsonl", "dist/build-manifest.json"]
);

const matrixScenarios = matrix.scenarios ?? [];
const viewportDprCombos = new Set(matrixScenarios.filter((s) => s.tier === "base").map((s) => `${s.viewport}-dpr${s.dpr}`));
const r1Pass = matrixScenarios
  .filter((s) => s.tier === "base")
  .every((s) =>
    s.readyMsSinceNavigation <= policy.thresholds.firstScreenReadyMs &&
    s.firstScreen?.visibleFragments === s.firstScreen?.totalFragments &&
    s.firstScreen?.visibleShare >= 1 &&
    fileSize(s.screenshotInitial) > 100_000
  );
addCheck(
  "R1",
  "要求1 两档 DPR/视口首屏完整可辨且≤2.5s",
  "基准语料四档首屏全部片段可见并在 2.5s 内完成",
  r1Pass && viewportDprCombos.size === 4,
  matrixScenarios.filter((s) => s.tier === "base").map((s) => ({
    scenario: s.scenarioId,
    readyMs: s.readyMsSinceNavigation,
    visible: `${s.firstScreen?.visibleFragments}/${s.firstScreen?.totalFragments}`,
    initialClarity: s.clarity,
    screenshot: s.screenshotInitial
  })),
  ["artifacts/poster-matrix.json", "artifacts/screenshots/"]
);

const interactionActions = new Set(["drag-move", "zoom", "zoom-button", "zoom-in", "zoom-out", "wheel", "bring-to-front", "move-forward", "move-backward", "send-to-back"]);
const latencyByScenario = new Map();
for (const scenario of matrixScenarios) {
  const records = drawRows.filter((row) => row.scenario === scenario.scenarioId && typeof row.latencyMs === "number" && interactionActions.has(row.action));
  const values = records.map((row) => row.latencyMs).sort((a, b) => a - b);
  const over150 = values.filter((value) => value > policy.thresholds.stutterLatencyMs).length;
  const over600 = values.filter((value) => value > policy.thresholds.baseInteractionMaxMs).length;
  latencyByScenario.set(scenario.scenarioId, {
    samples: values.length,
    p95Ms: percentile(values, 0.95),
    maxMs: values.length ? round(Math.max(...values), 3) : null,
    over150,
    over600,
    stutterRatio: values.length ? round(over150 / values.length, 5) : 0
  });
}
const r2Pass = matrixScenarios.every((s) => {
  const stats = latencyByScenario.get(s.scenarioId);
  const p95Limit = s.tier === "triple" ? policy.thresholds.tripleInteractionP95Ms : policy.thresholds.baseInteractionP95Ms;
  return stats.samples >= 40 &&
    stats.p95Ms <= p95Limit &&
    stats.maxMs <= policy.thresholds.baseInteractionMaxMs &&
    stats.over600 === 0 &&
    stats.stutterRatio <= policy.thresholds.stutterRatioMax;
});
addCheck(
  "R2",
  "要求2 连续拖拽缩放延迟与卡顿率",
  "所有矩阵会话 p95≤150ms、max≤600ms、超阈比例≤5%",
  r2Pass,
  Object.fromEntries(latencyByScenario),
  ["artifacts/poster-draw-records.jsonl", "artifacts/poster-matrix.json"]
);

const frameMap = new Map();
for (const row of drawRows) {
  const key = `${row.scenario}|${row.frameAt}`;
  if (!frameMap.has(key)) frameMap.set(key, row);
}
const frames = [...frameMap.values()];
const phaseNames = ["textMs", "svgMs", "compositeMs", "totalMs"];
const phaseSummary = {};
for (const phase of phaseNames) {
  const values = frames.map((frame) => frame.phases?.[phase]).filter((value) => typeof value === "number").sort((a, b) => a - b);
  phaseSummary[phase] = {
    frames: values.length,
    p50Ms: percentile(values, 0.5),
    p95Ms: percentile(values, 0.95),
    maxMs: values.length ? round(Math.max(...values), 3) : null,
    totalMs: round(values.reduce((sum, value) => sum + value, 0), 3)
  };
}
const slowRecords = drawRows
  .filter((row) => typeof row.latencyMs === "number" && row.latencyMs > policy.thresholds.stutterLatencyMs)
  .map((row) => ({ scenario: row.scenario, action: row.action, fragmentId: row.fragmentId ?? null, latencyMs: row.latencyMs, frameAt: row.frameAt }));
writeFileSync(resolve(artifacts, "poster-draw-summary.json"), `${JSON.stringify({
  recordCount: drawRows.length,
  uniqueFrameCount: frames.length,
  recordCap: caps.drawRecords,
  phaseSummary,
  latencyByScenario: Object.fromEntries(latencyByScenario),
  slowRecords,
  slowRecordCount: slowRecords.length,
  categoryContribution: {
    textBlockReflowMs: phaseSummary.textMs.totalMs,
    svgFragmentRedrawMs: phaseSummary.svgMs.totalMs,
    canvasCompositeMs: phaseSummary.compositeMs.totalMs,
    measuredFrameTotalMs: phaseSummary.totalMs.totalMs
  }
}, null, 2)}\n`, "utf8");
addCheck(
  "R7",
  "要求7 绘制分位、最大值、超阈与三类开销归因",
  "绘制记录含文字重排、SVG 重绘、画布合成及卡顿片段/动作",
  drawRows.length > 0 && drawRows.length <= caps.drawRecords && frames.length > 0 && phaseSummary.totalMs.maxMs !== null && slowRecords.length === 0,
  { recordCount: drawRows.length, uniqueFrames: frames.length, phaseSummary, slowRecordCount: slowRecords.length },
  ["artifacts/poster-draw-records.jsonl", "artifacts/poster-draw-summary.json"]
);

const bufferBudgetPass = bufferRows.every((account) =>
  account.withinBudget === true &&
  account.pixels <= account.maxAllowedPixels + 1 &&
  account.bufferToViewportCssRatio <= policy.thresholds.bufferPixelsToCssViewportMax + 1e-6 &&
  account.bufferToStageCssRatio <= policy.thresholds.bufferPixelsToCssViewportMax + 1e-6
);
const finalClarityPass = matrixScenarios.every((s) => s.finalClaritySummary?.allPass === true && (s.finalClarityFailures?.length ?? 0) === 0);
const pairClarityPass = comparisonRows.every((row) => row.editor?.clarity?.pass === true && row.share?.clarity?.pass === true);
const bufferSummary = {
  count: bufferRows.length,
  cap: caps.bufferAccounts,
  maxBufferToViewportCssRatio: round(Math.max(...bufferRows.map((a) => a.bufferToViewportCssRatio)), 6),
  maxBufferToStageCssRatio: round(Math.max(...bufferRows.map((a) => a.bufferToStageCssRatio)), 6),
  budgetBreachCount: bufferRows.filter((a) => !a.withinBudget).length,
  reasonCounts: bufferRows.reduce((counts, account) => { counts[account.reason] = (counts[account.reason] ?? 0) + 1; return counts; }, {}),
  latestByScenario: Object.fromEntries([...new Set(bufferRows.map((a) => a.scenario))].map((scenario) => {
    const accounts = bufferRows.filter((a) => a.scenario === scenario);
    return [scenario, accounts.at(-1)];
  }))
};
writeFileSync(resolve(artifacts, "poster-ledger-summary.json"), `${JSON.stringify(bufferSummary, null, 2)}\n`, "utf8");
addCheck(
  "R3",
  "要求3 后备缓冲像素上限与 100% 清晰度",
  "所有 DPR/缩放账目≤2×视口像素，100% 可见元素清晰度判定通过",
  bufferRows.length > 0 && bufferRows.length <= caps.bufferAccounts && bufferBudgetPass && finalClarityPass && pairClarityPass,
  bufferSummary,
  ["artifacts/poster-buffer-ledger.jsonl", "artifacts/poster-ledger-summary.json", "artifacts/poster-matrix.json"]
);

const pairResults = matrix.sessionPairs ?? [];
const sessionStructurePass = pairResults.length === 2 &&
  pairResults.every((pair) => pair.expectedCheck?.match === true && pair.comparison?.allMatch === true && pair.comparison?.mismatchCount === 0) &&
  comparisonRows.length === 320 &&
  comparisonRows.every((row) => row.match === true && row.layerOrderMatch && row.positionMatch && row.screenMatch && row.styleMatch && row.clarityMatch && row.pixelHashMatch);
const sessionSummary = {
  rowCount: comparisonRows.length,
  cap: caps.sessionComparisonRows,
  pairs: pairResults,
  tierRowCounts: comparisonRows.reduce((counts, row) => { counts[row.tier] = (counts[row.tier] ?? 0) + 1; return counts; }, {}),
  mismatchRows: comparisonRows.filter((row) => !row.match).length
};
writeFileSync(resolve(artifacts, "poster-session-summary.json"), `${JSON.stringify(sessionSummary, null, 2)}\n`, "utf8");
addCheck(
  "R4",
  "要求4 共享链接第二会话逐项一致",
  "图层顺序、位置、屏幕矩形、样式、清晰度与像素指纹零不一致",
  sessionStructurePass && comparisonRows.length <= caps.sessionComparisonRows && shareRequests.length === 2,
  sessionSummary,
  ["artifacts/poster-session-comparison.jsonl", "artifacts/poster-session-summary.json", "dist/share/"]
);

const scaleRatios = matrixScenarios
  .filter((s) => s.tier === "triple")
  .map((triple) => {
    const base = matrixScenarios.find((s) => s.tier === "base" && s.viewport === triple.viewport && s.dpr === triple.dpr);
    return { scenario: triple.scenarioId, baseReadyMs: base?.readyMsSinceNavigation ?? null, tripleReadyMs: triple.readyMsSinceNavigation, ratio: base ? round(triple.readyMsSinceNavigation / base.readyMsSinceNavigation, 4) : null };
  });
const medianScaleRatio = median(scaleRatios.map((item) => item.ratio).filter(Boolean));
const tripleLatencyPass = matrixScenarios
  .filter((s) => s.tier === "triple")
  .every((s) => {
    const stats = latencyByScenario.get(s.scenarioId);
    return stats.p95Ms <= policy.thresholds.tripleInteractionP95Ms && stats.maxMs <= policy.thresholds.baseInteractionMaxMs;
  });
const tripleMemory = memory.tripleDesktopSession;
const memoryPass = memory.browserPeakRssMiB <= policy.thresholds.browserPeakRssMiBMax &&
  Boolean(tripleMemory) &&
  tripleMemory.samples.length === policy.memoryRounds &&
  tripleMemory.roundGrowthMiB <= policy.thresholds.memoryRoundRssGrowthMiBMax &&
  tripleMemory.rssSlopeMiBPerRound <= 1 &&
  memory.phasePeaks?.matrixBrowserPeakRssMiB <= policy.thresholds.browserPeakRssMiBMax;
addCheck(
  "R5",
  "要求5 三倍语料首屏、延迟与内存趋势",
  "三倍规模中位首屏倍率≤1.4、p95≤200ms、峰值内存受限且轮次不累积",
  medianScaleRatio <= policy.thresholds.tripleFirstScreenGrowthRatioMax && tripleLatencyPass && memoryPass,
  { scaleRatios, medianScaleRatio, tripleLatency: Object.fromEntries([...latencyByScenario].filter(([id]) => id.startsWith("triple-"))), memory },
  ["artifacts/poster-matrix.json", "artifacts/poster-memory.json", "artifacts/poster-draw-summary.json"]
);

addCheck(
  "R6",
  "要求6 缩放/DPR 缓冲账目可回看且受条数约束",
  "每次缩放/DPR 切换均有宽高、像素总量、视口关系和清晰度对应",
  bufferRows.length > 0 && bufferRows.length <= caps.bufferAccounts && bufferSummary.budgetBreachCount === 0 &&
    bufferRows.some((a) => a.reason === "zoom") &&
    bufferRows.some((a) => a.reason.includes("cdp-dpr") || a.reason.includes("dpr")),
  bufferSummary,
  ["artifacts/poster-buffer-ledger.jsonl", "artifacts/poster-ledger-summary.json"]
);

addCheck(
  "R8",
  "要求8 编辑/共享逐项对照记录受上限约束",
  "320 条对照覆盖顺序、位置与清晰度，可直接核验",
  comparisonRows.length === 320 && comparisonRows.length <= caps.sessionComparisonRows && sessionSummary.mismatchRows === 0,
  sessionSummary,
  ["artifacts/poster-session-comparison.jsonl", "artifacts/poster-session-summary.json"]
);

addCheck(
  "CAPS",
  "记录总量上限",
  "缓冲、绘制、对照与请求记录均未超过策略声明上限",
  recordsWithinCaps,
  recordCapChecks,
  ["policy/evaluation-policy.json"]
);

const passed = checks.every((check) => check.passed);
const acceptance = {
  schema: "poster-acceptance/v1",
  generatedAt: new Date().toISOString(),
  uid: "42a8691e-default-1250",
  buildId: manifest.buildId,
  passed,
  thresholdPolicy: policy.thresholds,
  recordCaps: caps,
  checks,
  metrics: {
    matrixScenarioCount: matrixScenarios.length,
    bufferAccounts: bufferRows.length,
    drawRecords: drawRows.length,
    comparisonRows: comparisonRows.length,
    serverRequests: serverRequests.length,
    medianScaleRatio,
    memoryPeakRssMiB: memory.browserPeakRssMiB,
    phaseSummary
  }
};
writeFileSync(resolve(artifacts, "acceptance.json"), `${JSON.stringify(acceptance, null, 2)}\n`, "utf8");

const markdownTable = (rows, columns) => {
  const header = `| ${columns.map((column) => column.label).join(" | ")} |\n| ${columns.map(() => "---").join(" | ")} |`;
  const body = rows.map((row) => `| ${columns.map((column) => column.value(row)).join(" | ")} |`).join("\n");
  return `${header}\n${body}`;
};

const requirementRows = checks.map((check) => ({ ...check, status: check.passed ? "通过" : "未通过" }));
const matrixTable = markdownTable(matrixScenarios, [
  { label: "档位", value: (s) => s.scenarioId },
  { label: "首屏 ms", value: (s) => s.readyMsSinceNavigation },
  { label: "可见片段", value: (s) => `${s.firstScreen.visibleFragments}/${s.firstScreen.totalFragments}` },
  { label: "p95 ms", value: (s) => latencyByScenario.get(s.scenarioId)?.p95Ms ?? "-" },
  { label: "max ms", value: (s) => latencyByScenario.get(s.scenarioId)?.maxMs ?? "-" },
  { label: "超阈/样本", value: (s) => `${latencyByScenario.get(s.scenarioId)?.over150 ?? "-"}/${latencyByScenario.get(s.scenarioId)?.samples ?? "-"}` },
  { label: "缓冲", value: (s) => `${s.latestBuffer.width}×${s.latestBuffer.height}` },
  { label: "/视口像素", value: (s) => s.latestBuffer.bufferToViewportCssRatio },
  { label: "100%清晰", value: (s) => s.finalClaritySummary?.allPass ? "通过" : "未通过" }
]);
const phaseTable = markdownTable(phaseNames.map((name) => ({ name, ...phaseSummary[name] })), [
  { label: "开销", value: (row) => ({ textMs: "文字块重排", svgMs: "SVG 重绘", compositeMs: "画布合成", totalMs: "单帧总耗时" })[row.name] },
  { label: "样本帧", value: (row) => row.frames },
  { label: "p50 ms", value: (row) => row.p50Ms },
  { label: "p95 ms", value: (row) => row.p95Ms },
  { label: "max ms", value: (row) => row.maxMs },
  { label: "累计 ms", value: (row) => row.totalMs }
]);
const pairTable = markdownTable(pairResults, [
  { label: "语料", value: (p) => p.tier },
  { label: "序列终态", value: (p) => p.expectedCheck.match ? "一致" : "不一致" },
  { label: "对照行", value: (p) => p.comparison.comparedRows },
  { label: "不一致", value: (p) => p.comparison.mismatchCount },
  { label: "相机/缓冲/视口", value: (p) => `${p.comparison.cameraMatch}/${p.comparison.backingMatch}/${p.comparison.viewportMatch}` },
  { label: "裁定", value: (p) => p.comparison.allMatch ? "零差异" : "失败" }
]);

const report = `# 海报画布联合验收报告\n\n- UID: \`42a8691e-default-1250\`\n- 构建 ID: \`${manifest.buildId}\`\n- 生成时间: ${acceptance.generatedAt}\n- 总体结论: **${passed ? "全部通过" : "存在未通过项"}**\n\n## 要求裁定\n\n${markdownTable(requirementRows, [
  { label: "编号", value: (c) => c.id },
  { label: "要求", value: (c) => c.requirement },
  { label: "结论", value: (c) => c.status },
  { label: "关键证据", value: (c) => Array.isArray(c.evidence) ? c.evidence.join("<br>") : String(c.evidence) }
])}\n\n## 真实 Chromium 矩阵\n\n${matrixTable}\n\n首屏阈值 2500 ms；交互 p95 阈值 150 ms（三倍语料 200 ms）；单样本最大阈值 600 ms；超 150 ms 卡顿比例上限 5%；后备缓冲像素/视口 CSS 像素上限 2。\n\n## 绘制开销归因\n\n${phaseTable}\n\n超阈延迟记录数: **${slowRecords.length}**。明细见 \`artifacts/poster-draw-records.jsonl\`，汇总见 \`artifacts/poster-draw-summary.json\`。\n\n## 共享会话对照\n\n${pairTable}\n\n逐项 320 行见 \`artifacts/poster-session-comparison.jsonl\`；每条覆盖图层顺序、z/orderIndex、位置、屏幕矩形、样式、清晰度指标与 32×32 像素指纹。\n\n## 三倍规模与内存\n\n- 中位首屏倍率: \`${medianScaleRatio}\`（上限 ${policy.thresholds.tripleFirstScreenGrowthRatioMax}）\n- 浏览器进程树峰值 RSS: \`${memory.browserPeakRssMiB} MiB\`（上限 ${policy.thresholds.browserPeakRssMiBMax} MiB）\n- 三倍连续 8 轮 RSS 增长: \`${memory.tripleDesktopSession?.roundGrowthMiB ?? "-"} MiB\`，斜率 \`${memory.tripleDesktopSession?.rssSlopeMiBPerRound ?? "-"} MiB/轮\`\n- 矩阵浏览器峰值: \`${memory.phasePeaks?.matrixBrowserPeakRssMiB ?? "-"} MiB\`；共享/内存浏览器峰值: \`${memory.phasePeaks?.pairBrowserPeakRssMiB ?? "-"} MiB\`\n\n## 记录账目上限\n\n${markdownTable(Object.entries(recordCapChecks), [
  { label: "记录", value: ([name]) => name },
  { label: "实际条数", value: ([, item]) => item.count },
  { label: "上限", value: ([, item]) => item.cap },
  { label: "状态", value: ([, item]) => item.count <= item.cap ? "约束内" : "超限" }
])}\n\n## 复现方式\n\n\`\`\`bash\nnpm install\nnpm run verify\n\`\`\`\n\n\`npm run verify\` 依次执行 TypeScript 严格检查、确定性语料生成、tsc 构建、本地静态服务 + Playwright/Chromium 矩阵审计和独立验收。所有资源均在本地，不依赖外部账号或在线站点。\n\n## 证据文件\n\n- \`artifacts/acceptance.json\` / \`artifacts/acceptance.md\`: 机器与人类可读最终裁定。\n- \`artifacts/poster-matrix.json\`: 8 个真实 Chromium 档位会话、首屏、延迟、缓冲和错误记录。\n- \`artifacts/poster-buffer-ledger.jsonl\` / \`poster-ledger-summary.json\`: 每次缩放与 DPR 切换账目。\n- \`artifacts/poster-draw-records.jsonl\` / \`poster-draw-summary.json\`: 单次绘制、分位、超阈与三类开销。\n- \`artifacts/poster-session-comparison.jsonl\` / \`poster-session-summary.json\`: 编辑与共享会话逐项对照。\n- \`artifacts/poster-memory.json\`: RSS 峰值与连续轮次趋势。\n- \`artifacts/build-correspondence.json\` / \`server-requests.jsonl\` / \`dist/build-manifest.json\`: 构建产物、哈希、托管请求与浏览器对应关系。\n- \`artifacts/screenshots/\`: 各档位首屏/终态及共享会话截图。\n`;

writeFileSync(resolve(artifacts, "acceptance.md"), report, "utf8");
writeFileSync(resolve(artifacts, "ACCEPTANCE_REPORT.md"), report, "utf8");
writeFileSync(resolve(artifacts, "browser-audit.md"), `# 真实 Chromium 浏览器审计摘要\n\n构建 ${manifest.buildId}；${chromiumVersion}；Playwright ${matrix.playwrightVersion}。\n\n${matrixTable}\n\n- 外部请求: ${externalRequests.length}\n- 页面错误: ${pageErrors.length}\n- 非 404 控制台错误: ${consoleErrors.length}\n- 共享对照不一致: ${sessionSummary.mismatchRows}\n\n详见 \`artifacts/poster-matrix.json\`、\`artifacts/browser-audit.json\` 与截图目录。\n`, "utf8");
writeFileSync(resolve(artifacts, "performance-report.md"), `# 交互与内存性能报告\n\n## 延迟分位\n\n${matrixTable}\n\n## 绘制开销\n\n${phaseTable}\n\n## 三倍规模与内存\n\n- 中位首屏倍率: ${medianScaleRatio}\n- 三倍 p95 上限: ${policy.thresholds.tripleInteractionP95Ms} ms；实测见上表。\n- 进程树峰值 RSS: ${memory.browserPeakRssMiB}/${policy.thresholds.browserPeakRssMiBMax} MiB。\n- 8 轮缩放/拖拽 RSS 增长: ${memory.tripleDesktopSession?.roundGrowthMiB ?? "-"} MiB；斜率: ${memory.tripleDesktopSession?.rssSlopeMiBPerRound ?? "-"}。\n\n明细: \`artifacts/poster-draw-summary.json\`、\`artifacts/poster-memory.json\`。\n`, "utf8");

console.log(`acceptance ${passed ? "PASSED" : "FAILED"}: ${checks.filter((c) => c.passed).length}/${checks.length} checks`);
for (const check of checks) console.log(`${check.passed ? "PASS" : "FAIL"} ${check.id} ${check.title}`);
if (!passed) process.exitCode = 1;
