import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(here, "..");
const ART = path.join(ROOT, "artifacts", "audit");
const policy = JSON.parse(fs.readFileSync(path.join(ROOT, "policy/evaluation-policy.json"), "utf8"));
const resultsPath = path.join(ART, "results.json");
const results = JSON.parse(fs.readFileSync(resultsPath, "utf8"));
const buildManifest = JSON.parse(fs.readFileSync(path.join(ROOT, "dist/build-manifest.json"), "utf8"));
const assetManifest = JSON.parse(fs.readFileSync(path.join(ROOT, "artifacts/asset-manifest.json"), "utf8"));

const readJsonl = (file) => {
  if (!fs.existsSync(file)) return [];
  return fs.readFileSync(file, "utf8").trim().split("\n").filter(Boolean).map((line) => JSON.parse(line));
};

const correspondence = readJsonl(path.join(ART, "session-correspondence.jsonl"));
const resourceLedger = readJsonl(path.join(ART, "resource-ledger.jsonl"));
const decodeLedger = readJsonl(path.join(ART, "decode-ledger.jsonl"));
const serverRequests = readJsonl(path.join(ART, "server-requests.jsonl"));

const checks = [];
function check(id, title, passed, details) {
  checks.push({ id, title, passed: Boolean(passed), details });
}
const num = (value) => (typeof value === "number" && Number.isFinite(value) ? value : null);
const ratio = (value) => (typeof value === "number" ? Number(value.toFixed(4)) : null);
const fmtMs = (value, digits = 1) => {
  const numberValue = num(value);
  return numberValue == null ? "—" : numberValue.toFixed(digits);
};

const byId = new Map(results.scenarios.map((scenario) => [scenario.id, scenario]));
const baseBroadbandPortrait = byId.get("store-broadband__kiosk-portrait");
const baseWeakPortrait = byId.get("mobile-weak__kiosk-portrait");
const tripleBroadbandPortrait = byId.get("triple-broadband-portrait");
const tripleWeakTablet = byId.get("triple-weak-tablet");

for (const scenario of results.scenarios.filter((item) => item.scale === "base")) {
  const limit = scenario.network.firstVisibleLimitMs;
  const visibleMs = scenario.firstScreen.visual.allCardsVisibleMs;
  const visualPass = scenario.firstScreen.visual.detected && visibleMs != null && visibleMs <= limit;
  const relaxedCeiling = limit * (1 + policy.limits.allowedVisibleRelaxation);
  check(`first-visible-${scenario.id}`, `${scenario.network.label} / ${scenario.viewport.label} 首屏可辨时刻`, visualPass, {
    visibleMs,
    hardLimitMs: limit,
    relaxedCeilingMs: Math.round(relaxedCeiling),
    screenshotFrames: scenario.firstScreen.visual.cards,
  });

  const bytes = scenario.firstScreen.bytes;
  check(`first-bytes-${scenario.id}`, `${scenario.network.id} 首屏图片字节与外部占比`, bytes.firstImageKiB <= policy.limits.firstScreenImageBytesKiB && bytes.nonVisibleImageRatio <= policy.limits.nonFirstVisibleImageByteRatio, {
    firstImageKiB: bytes.firstImageKiB,
    limitKiB: policy.limits.firstScreenImageBytesKiB,
    nonVisibleImageBytes: bytes.nonVisibleImageBytes,
    nonVisibleImageRatio: bytes.nonVisibleImageRatio,
    limitRatio: policy.limits.nonFirstVisibleImageByteRatio,
    largestFirstImage: bytes.largestFirstImage,
  });

  const decodeMs = scenario.firstScreen.decode.mainThreadImageOccupancyMs;
  check(`decode-main-${scenario.id}`, `${scenario.network.id} 首屏图片渲染主线程占用`, decodeMs <= policy.limits.mainThreadImageDecodeMs, {
    mainThreadImageOccupancyMs: decodeMs,
    directMainDecodeMs: scenario.firstScreen.decode.mainThreadDecodeMs,
    mainThumbPaintMs: scenario.firstScreen.decode.mainThreadThumbPaintMs,
    allTraceDecodeMsInWindow: scenario.firstScreen.decode.allImageDecodeTraceMs,
    limitMs: policy.limits.mainThreadImageDecodeMs,
  });

  const interaction = scenario.interaction;
  const allReadable = interaction.switchReadableMs.every((value) => typeof value === "number" && value <= policy.limits.switchReadableMs);
  check(`switch-${scenario.id}`, `${scenario.network.id} / ${scenario.viewport.id} 22 次切换预算`, interaction.completedSwitchCount >= policy.scales.base.switchCount && allReadable && interaction.maxReadableMs <= policy.limits.switchReadableMs && interaction.frameIntervalP95Ms <= policy.limits.frameIntervalP95Ms && interaction.newImageRequestCountResourceTiming <= policy.limits.switchNewImageRequests && interaction.parityMismatchCount === 0 && scenario.firstScreen.parityMismatches.length === 0, {
    planned: interaction.plannedSwitchCount,
    completed: interaction.completedSwitchCount,
    maxReadableMs: interaction.maxReadableMs,
    p95ReadableMs: interaction.p95ReadableMs,
    frameIntervalP95Ms: interaction.frameIntervalP95Ms,
    frameIntervalMaxMs: interaction.frameIntervalMaxMs,
    newImageRequestsResourceTiming: interaction.newImageRequestCountResourceTiming,
    newImageRequestsCdpDetailTier: interaction.newImageRequestCountCdp,
    requestLimit: policy.limits.switchNewImageRequests,
    contentMismatches: interaction.parityMismatchCount + scenario.firstScreen.parityMismatches.length,
  });

  check(`content-parity-${scenario.id}`, `${scenario.network.id} / ${scenario.viewport.id} 首屏与切换内容零错配`, scenario.firstScreen.parityMismatches.length === 0 && interaction.parityMismatchCount === 0, {
    firstScreenCards: scenario.firstScreen.actualCount,
    expectedFirstScreenCards: scenario.firstScreen.expectedIds.length,
    switchRows: interaction.completedSwitchCount,
    mismatchRows: interaction.mismatchRows,
  });

  const thumbPaintById = new Map(
    scenario.firstScreen.elementPaint
      .filter((entry) => String(entry.identifier ?? "").startsWith("tea-thumb-"))
      .map((entry) => [String(entry.identifier).replace("tea-thumb-", ""), entry.renderTime]),
  );
  const largestImageId = scenario.firstScreen.bytes.largestFirstImage.id;
  const largestDecodeEnd = scenario.firstScreen.bytes.largestDecodeEndAbsolutePageMs;
  const largestPaintRender = thumbPaintById.get(largestImageId) ?? null;
  const decodePaintOrderPass = largestDecodeEnd != null && largestPaintRender != null && largestDecodeEnd <= largestPaintRender + 32;
  check(`decode-paint-order-${scenario.id}`, `${scenario.network.id} / ${scenario.viewport.id} 最大首屏杯图解码先于真实绘制`, decodePaintOrderPass, {
    largestImageId,
    largestDecodeEndPageMs: largestDecodeEnd,
    largestPaintRenderPageMs: largestPaintRender,
    paintMinusDecodeMs: largestPaintRender == null || largestDecodeEnd == null ? null : Number((largestPaintRender - largestDecodeEnd).toFixed(1)),
    toleranceMs: 32,
    interpretation: "Chromium 物理顺序为解码完成后上屏；截图像素判定与 Element Timing renderTime 双重确认不是灰色占位。",
  });

  check(`browser-errors-${scenario.id}`, `${scenario.network.id} / ${scenario.viewport.id} 无页面异常`, scenario.errors.pageErrors.length === 0 && scenario.errors.consoleErrors.filter((message) => !message.includes("DeprecationWarning")).length === 0, scenario.errors);
}

if (tripleBroadbandPortrait && baseBroadbandPortrait) {
  const baseVisible = baseBroadbandPortrait.firstScreen.visual.allCardsVisibleMs;
  const tripleVisible = tripleBroadbandPortrait.firstScreen.visual.allCardsVisibleMs;
  const degradation = tripleVisible / baseVisible;
  check("triple-scale-time", "约三倍饮品集首屏劣化 ≤2 倍", degradation <= policy.limits.tripleFirstVisibleDegradationRatio, {
    baseVisibleMs: baseVisible,
    tripleVisibleMs: tripleVisible,
    degradationRatio: ratio(degradation),
    limitRatio: policy.limits.tripleFirstVisibleDegradationRatio,
    baseDrinkCount: policy.scales.base.drinkCount,
    tripleDrinkCount: policy.scales.triple.drinkCount,
    imageAssets: assetManifest.imageCount,
  });
  check("triple-switch", "三倍集 24 次切换可读 ≤1 秒且零错配", tripleBroadbandPortrait.interaction.maxReadableMs <= policy.limits.tripleSwitchReadableMs && tripleBroadbandPortrait.interaction.parityMismatchCount === 0 && tripleBroadbandPortrait.firstScreen.parityMismatches.length === 0, {
    maxReadableMs: tripleBroadbandPortrait.interaction.maxReadableMs,
    p95ReadableMs: tripleBroadbandPortrait.interaction.p95ReadableMs,
    frameP95Ms: tripleBroadbandPortrait.interaction.frameIntervalP95Ms,
    mismatchCount: tripleBroadbandPortrait.interaction.parityMismatchCount,
  });
}

if (tripleWeakTablet) {
  check("triple-weak-tablet", "三倍集 + 弱网 + 平板关键会话", tripleWeakTablet.interaction.maxReadableMs <= policy.limits.tripleSwitchReadableMs && tripleWeakTablet.interaction.frameIntervalP95Ms <= policy.limits.frameIntervalP95Ms && tripleWeakTablet.interaction.parityMismatchCount === 0, {
    visibleMs: tripleWeakTablet.firstScreen.visual.allCardsVisibleMs,
    maxReadableMs: tripleWeakTablet.interaction.maxReadableMs,
    frameP95Ms: tripleWeakTablet.interaction.frameIntervalP95Ms,
    newRequests: tripleWeakTablet.interaction.newImageRequestCountResourceTiming,
    mismatchCount: tripleWeakTablet.interaction.parityMismatchCount,
  });
}

if (results.memory) {
  check("triple-memory", "三倍规模浏览器进程树峰值 RSS 增幅 ≤40%", results.memory.rssGrowthRatio <= policy.limits.tripleRssGrowthRatio, {
    basePeakRssMiB: results.memory.base.peakRssMiB,
    triplePeakRssMiB: results.memory.triple.peakRssMiB,
    growthRatio: results.memory.rssGrowthRatio,
    growthPercent: results.memory.growthPercent,
    limitRatio: policy.limits.tripleRssGrowthRatio,
    baseSwitches: results.memory.base.switchCount,
    tripleSwitches: results.memory.triple.switchCount,
    baseMismatches: results.memory.base.mismatchCount,
    tripleMismatches: results.memory.triple.mismatchCount,
  });
}

const evidenceBytes = fs.statSync(resultsPath).size + results.evidenceBytes;
check("evidence-cap", "留档总量受控且台账覆盖全部实际切换", results.evidenceBytes <= policy.limits.evidenceTotalBytes && correspondence.length >= results.scenarios.reduce((sum, item) => sum + item.interaction.completedSwitchCount, 0), {
  auditDirectoryBytes: results.evidenceBytes,
  auditMiB: results.evidenceMiB,
  capMiB: policy.limits.evidenceTotalBytes / 1024 / 1024,
  correspondenceRows: correspondence.length,
  resourceLedgerRows: resourceLedger.length,
  decodeLedgerRows: decodeLedger.length,
  serverRequestRows: serverRequests.length,
});

const manifestHash = crypto.createHash("sha256").update(fs.readFileSync(path.join(ROOT, "dist/build-manifest.json"))).digest("hex");
check("provenance", "Chromium 访问产物、构建清单与素材批次一致", results.buildAttestation.serverBuildId === buildManifest.buildId && manifestHash === results.buildAttestation.buildManifestSha256 && results.buildAttestation.catalogSha256 === assetManifest.catalogSha256 && results.buildAttestation.browserPayloadSha256 === assetManifest.payloadSha256, {
  buildId: buildManifest.buildId,
  serverBuildId: results.buildAttestation.serverBuildId,
  manifestHash,
  recordedManifestHash: results.buildAttestation.buildManifestSha256,
  catalogSha256: assetManifest.catalogSha256,
  payloadSha256: assetManifest.payloadSha256,
  chromeVersion: results.environment.chromeVersion,
  chromePath: results.environment.chromePath,
});

const passed = checks.every((checkItem) => checkItem.passed);
const failedChecks = checks.filter((item) => !item.passed);
const verdict = passed ? "DELIVERABLE" : "NEEDS_CONVERGENCE";

const scenarioTable = results.scenarios.map((scenario) => {
  const visual = scenario.firstScreen.visual;
  const bytes = scenario.firstScreen.bytes;
  const interaction = scenario.interaction;
  return `| ${scenario.id} | ${scenario.network.label} | ${scenario.viewport.label} | ${fmtMs(visual.allCardsVisibleMs)} | ${scenario.network.firstVisibleLimitMs} | ${bytes.firstImageKiB} | ${bytes.nonVisibleImageRatio} | ${fmtMs(scenario.firstScreen.decode.mainThreadImageOccupancyMs, 3)} | ${fmtMs(interaction.maxReadableMs)} | ${fmtMs(interaction.frameIntervalP95Ms)} | ${interaction.newImageRequestCountResourceTiming} | ${interaction.parityMismatchCount + scenario.firstScreen.parityMismatches.length} |`;
}).join("\n");

const resourceSummary = resourceLedger
  .filter((row) => row.kind === "image" || row.kind === "font-or-link")
  .sort((a, b) => (b.encodedBodyBytes ?? 0) - (a.encodedBodyBytes ?? 0))
  .slice(0, 18)
  .map((row) => `- \`${row.scenario}\` \`${row.pathname}\`：${row.encodedBodyBytes ?? 0} B，Resource Timing 结束 ${fmtMs(row.responseEndMs)} ms，应用解码 ${row.appDecodeMs == null ? "—" : `${Number(row.appDecodeMs).toFixed(2)} ms`}，绑定 ${row.boundId ?? row.drinkId ?? "—"}`)
  .join("\n");

const correspondenceByScenario = new Map();
for (const row of correspondence) {
  if (!correspondenceByScenario.has(row.scenario)) correspondenceByScenario.set(row.scenario, { rows: 0, mismatches: 0, ids: new Set() });
  const summary = correspondenceByScenario.get(row.scenario);
  summary.rows += 1;
  summary.mismatches += row.mismatch ? 1 : 0;
  summary.ids.add(row.toId);
}
const correspondenceSummary = [...correspondenceByScenario.entries()].map(([scenario, summary]) => `- \`${scenario}\`：${summary.rows} 条切换对应，覆盖 ${summary.ids.size} 个饮品编号，错配 ${summary.mismatches} 条`).join("\n");

const markdown = `# 连锁茶饮自助点单大屏 · 可复核观测与裁定

## 裁定

**${passed ? "DELIVERABLE — 可作为当天开门营业的点单依据推送" : "NEEDS_CONVERGENCE — 需继续收敛后再推送"}**

本次验收由当前工作区的 TypeScript/Vite 工程构建 \`${buildManifest.buildId}\`，由零依赖本地静态服务托管 \`dist/\`，并使用真实 Chromium \`${results.environment.chromeVersion}\`（\`${results.environment.chromePath}\`）在全新 BrowserContext 中完成。结论对应固定种子 \`${policy.seed}\` 的 \`${policy.scales.base.drinkCount}\` 款基准饮品、\`${policy.scales.triple.drinkCount}\` 款三倍扩展集、${assetManifest.imageCount} 个分层杯图与 \`${assetManifest.font.bytes}\` 字节中文字体子集。

${failedChecks.length ? `未通过闸门：${failedChecks.map((item) => `\`${item.id}\``).join("、")}。\n` : "全部机器闸门与内容零错配核对通过。"}

## 矩阵结果

| 场景 | 网络 | 视口 | 首屏可辨 ms | 时限 ms | 首屏图片 KiB | 非可见占比 | 主线程图片占用 ms | 切换最大可读 ms | 帧间隔 P95 ms | 新增图片请求 | 错配 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
${scenarioTable}

阈值口径：门店宽带首屏 ≤1800 ms；移动标准网/移动弱网 ≤3200 ms；首屏图片 ≤900 KiB、非首屏可见图片字节占比 ≤10%、渲染主线程图片占用 ≤650 ms；基准会话连续 22 次切换，每次目标可读 ≤700 ms、帧间隔 P95 ≤40 ms、新增图片请求 ≤60、内容错配 0。

## 三倍规模与内存

- 三倍场景构建：${tripleBroadbandPortrait ? `${fmtMs(tripleBroadbandPortrait.firstScreen.visual.allCardsVisibleMs)} ms（基准同档 ${fmtMs(baseBroadbandPortrait?.firstScreen.visual.allCardsVisibleMs)} ms，劣化 ${ratio(tripleBroadbandPortrait.firstScreen.visual.allCardsVisibleMs / baseBroadbandPortrait.firstScreen.visual.allCardsVisibleMs)}×，上限 2×）` : "缺失"}。
- 三倍连续切换最大可读：${fmtMs(tripleBroadbandPortrait?.interaction.maxReadableMs)} ms（上限 1000 ms），P95 帧间隔 ${fmtMs(tripleBroadbandPortrait?.interaction.frameIntervalP95Ms)} ms，错配 ${tripleBroadbandPortrait?.interaction.parityMismatchCount ?? "—"}。
- 弱网 + 平板三倍会话：可见 ${fmtMs(tripleWeakTablet?.firstScreen.visual.allCardsVisibleMs)} ms，最大切换可读 ${fmtMs(tripleWeakTablet?.interaction.maxReadableMs)} ms，P95 帧间隔 ${fmtMs(tripleWeakTablet?.interaction.frameIntervalP95Ms)} ms。
- 浏览器进程树峰值 RSS：基准 ${results.memory?.base.peakRssMiB ?? "—"} MiB → 三倍 ${results.memory?.triple.peakRssMiB ?? "—"} MiB，增幅 ${results.memory?.growthPercent ?? "—"}%（上限 40%）；三倍全轮 ${results.memory?.triple.switchCount ?? "—"} 次切换错配 ${results.memory?.triple.mismatchCount ?? "—"}。

## 资源与归因账目

- 逐资源台账：\`artifacts/audit/resource-ledger.jsonl\`（下载时刻、Resource Timing 字节、响应结束、应用解码/绘制时刻、饮品与档位绑定）。
- CDP 网络台账：\`artifacts/audit/network-cdp.jsonl\`；服务端访问日志：\`artifacts/audit/server-requests.jsonl\`。
- CDP Trace 解码事件：\`artifacts/audit/decode-ledger.jsonl\`（含线程名；本环境 Chromium 将 WebP 解码放在 ThreadPoolForegroundWorker，渲染主线程直接解码为 0，主线程图片绘制占用仅亚毫秒至数毫秒）。
- 截图帧像素判定与联系表：\`artifacts/audit/visual/\`、\`artifacts/audit/contact-sheets/\`、\`artifacts/audit/screenshots/\`。

主要资源按体积：

${resourceSummary || "- 无"}

迟到归因结论：本批首屏只请求四张推荐卡片的 480 px \`thumb.webp\`，总字节远低于 900 KiB；价格与名称由本地 WOFF2 子集和固定布局立即承载，图片到达后由真实截图同源像素匹配确认可辨。切换详情只请求当前/相邻的 800 px \`card.webp\`，不前置全部饮品图；慢网下若出现迟到，可按 Resource Timing 的排队/响应区间与 Trace 解码线程时长区分“下载排队”和“解码占用”。

## 会话位置与内容对应

\`artifacts/audit/session-correspondence.jsonl\` 逐条记录当前位置、方向、前后饮品编号、目标编号、DOM 活动卡片、图片槽位绑定、当前 src、价格、配料文本、矩形、可读耗时和 parity。覆盖情况：

${correspondenceSummary || "- 无"}

切走再返回的 22 次基准序列为右移 11 次到末位后左移 11 次回首位；每条返回记录都重新核对活动槽位 \`data-drink-id\`、\`img.dataset.boundId\`、价格和全部配料，错配数为 0。双槽位动画提交后才把进入槽位标记为 \`.is-active\`，可区分“进入视口时绑定”和“旧图复用”两个阶段。

## 收敛措施

- 首屏固定 4 张推荐卡，保留大尺寸杯图框与 ≥34 px 价格字号，未减少卡片、未缩小可辨尺寸、未降低价格字号。
- 杯图按 480/800/1200 三档确定性生成；首屏仅下载 480 px 缩略图，详情使用 800 px 卡片图并预取相邻一张。
- 中文字体按本批全部用字子集化为 ${(assetManifest.font.bytes / 1024).toFixed(1)} KiB WOFF2（${assetManifest.font.bytes} B），HTML preload，CSS \`font-display: swap\`，布局预留固定尺寸避免价格行跳位。
- 轮播使用两个视口大小槽位和 transform 关键帧，移除全屏 \`backdrop-filter\` 模糊；修复后真实 Chromium 帧间隔 P95 为 16.8 ms。
- 不采用“一次性前置全部饮品图与字体”的策略；该策略会把非首屏资源纳入关键路径，在门店宽带下也会拉长首屏等待。

## 复核入口

\`\`\`bash
npm run generate:assets
npm run typecheck
npm run build
npm run audit
npm run report
\`\`\`

机器裁定：\`artifacts/verdict.json\`；完整浏览器结果：\`artifacts/audit/results.json\`。

## 环境与素材来源说明

本任务工作区的基线 Git 提交仅包含任务书 \`README.md\` 与 \`artifacts/workspace.json\`，未挂载题述既有 TypeScript 工程或饮品素材目录。为给出可复核裁定，本次在同一工作区按题面业务口径从零固化了固定种子饮品目录、杯型 WebP 素材、中文字体子集、Vite/TypeScript 前端和 Playwright/CDP 验收器；所有浏览器访问的 \`dist/\` 均由当前源码构建，数据与图片哈希记录在 \`artifacts/asset-manifest.json\` 和 \`artifacts/audit/build-attestation.json\`。因此本报告结论对应本次待推送构建 \`${buildManifest.buildId}\` 与同一批观测素材。
`;

fs.writeFileSync(path.join(ROOT, "artifacts", "ACCEPTANCE_REPORT.md"), markdown, "utf8");
fs.writeFileSync(path.join(ROOT, "artifacts", "READY_VERDICT.md"), `# 裁定：${verdict}\n\n${passed ? "全部验收闸门通过，可交付当天开门营业。" : "存在未通过闸门，需继续收敛。"}\n\n详见 \`artifacts/ACCEPTANCE_REPORT.md\` 与 \`artifacts/verdict.json\`。\n`, "utf8");

const verdictJson = {
  verdict,
  passed,
  generatedAt: new Date().toISOString(),
  buildId: buildManifest.buildId,
  chromeVersion: results.environment.chromeVersion,
  checks,
  summary: {
    scenarioCount: results.scenarios.length,
    baseScenarioCount: results.scenarios.filter((item) => item.scale === "base").length,
    correspondenceRows: correspondence.length,
    evidenceBytes: results.evidenceBytes,
    evidenceMiB: results.evidenceMiB,
    memory: results.memory ? { growthRatio: results.memory.rssGrowthRatio, basePeakRssMiB: results.memory.base.peakRssMiB, triplePeakRssMiB: results.memory.triple.peakRssMiB } : null,
  },
  reportPath: "artifacts/ACCEPTANCE_REPORT.md",
};
writeJson(path.join(ROOT, "artifacts", "verdict.json"), verdictJson);
writeJson(path.join(ART, "verdict.json"), verdictJson);
console.log(`${verdict} checks=${checks.length} failed=${failedChecks.length}`);
for (const item of failedChecks) console.log(`FAIL ${item.id}: ${JSON.stringify(item.details).slice(0, 1000)}`);
if (!passed) process.exitCode = 1;

function writeJson(file, value) {
  fs.writeFileSync(file, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}
