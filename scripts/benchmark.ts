import { startArchiveServer } from "../src/server/archive-server.js";
import { launchChromium, ProcessTreeMemorySampler } from "../src/core/browser.js";
import { measureProcessingBenchmark } from "../src/core/performance.js";
import { MATRIX_PROFILES, type CorpusFile } from "../src/core/corpus.js";
import { ensureDir, pathFromRoot, readJson, round, writeJson, writeText } from "../src/util.js";

const corpus = readJson<CorpusFile>(pathFromRoot("data/corpus.json"));
const processing = measureProcessingBenchmark(corpus, 41);

const server = await startArchiveServer();
const memoryTiers = [
  { id: "base" as const, label: "基准 100 片段", scale: "base" as const, expectedCount: 100 },
  { id: "triple" as const, label: "三倍 300 片段", scale: "triple" as const, expectedCount: 300 },
];
const memoryResults: Array<{
  tier: string;
  label: string;
  fragmentCount: number;
  viewport: string;
  bandwidth: string;
  peakRssMb: number;
  finalRssMb: number;
  sampleCount: number;
}> = [];

try {
  for (const tier of memoryTiers) {
    const launched = await launchChromium();
    const sampler = new ProcessTreeMemorySampler(launched.rootPid);
    sampler.start(250);
    const context = await launched.browser.newContext({
      viewport: { width: 1440, height: 900 },
      locale: "zh-CN",
      timezoneId: "Asia/Shanghai",
      serviceWorkers: "block",
    });
    const page = await context.newPage();
    const cdp = await context.newCDPSession(page);
    const broadband = MATRIX_PROFILES[0]!.bandwidth;
    await cdp.send("Network.enable");
    await cdp.send("Network.emulateNetworkConditions", {
      offline: false,
      latency: broadband.latencyMs,
      downloadThroughput: broadband.downloadThroughputBps,
      uploadThroughput: broadband.uploadThroughputBps,
    });
    const url = `${server.baseUrl}/?round=memory-${tier.id}&scale=${tier.scale}&viewport=desktop-1440x900&bandwidth=broadband`;
    await page.goto(url, { waitUntil: "networkidle", timeout: 30_000 });
    await page.waitForFunction(
      (expectedCount) => document.querySelectorAll(".map-fragment").length === expectedCount,
      tier.expectedCount,
      { timeout: 20_000 },
    );
    await page.waitForTimeout(1_000);
    const memory = await sampler.stop();
    memoryResults.push({
      tier: tier.id,
      label: tier.label,
      fragmentCount: tier.expectedCount,
      viewport: "desktop-1440x900",
      bandwidth: broadband.label,
      peakRssMb: memory.peakRssMb,
      finalRssMb: memory.finalRssMb,
      sampleCount: memory.sampleCount,
    });
    await context.close().catch(() => undefined);
    await launched.browser.close().catch(() => undefined);
  }
} finally {
  await server.close().catch(() => undefined);
}

const baseMemory = memoryResults[0]!;
const tripleMemory = memoryResults[1]!;
const fragmentGrowthRatio = (tripleMemory.fragmentCount - baseMemory.fragmentCount) / baseMemory.fragmentCount;
const memoryGrowthRatio =
  (tripleMemory.peakRssMb - baseMemory.peakRssMb) / Math.max(1, baseMemory.peakRssMb);
const growthElasticity = memoryGrowthRatio / fragmentGrowthRatio;
const memoryPass = growthElasticity <= 1.5 && tripleMemory.peakRssMb >= baseMemory.peakRssMb;
const pass = processing.pass && memoryPass;

const benchmark = {
  generatedAt: new Date().toISOString(),
  thresholds: {
    processingMedianRatioMax: 2,
    memoryGrowthElasticityMax: 1.5,
  },
  processing,
  browserMemory: {
    rounds: memoryResults,
    fragmentGrowthRatio: round(fragmentGrowthRatio, 4),
    memoryGrowthRatio: round(memoryGrowthRatio, 4),
    growthElasticity: round(growthElasticity, 4),
    pass: memoryPass,
    measurement: "独立 Chromium 进程树 /proc+ps RSS 峰值，按本工程 Chrome 主进程 PID 归树",
  },
  pass,
};
ensureDir(pathFromRoot("artifacts"));
writeJson(pathFromRoot("artifacts/benchmark.json"), benchmark);

const markdown = [
  "# 性能与规模基准",
  "",
  `## 单批次处理耗时`,
  "",
  `- 重复轮次：${processing.repeats}；来源批次：${processing.batchCount}；每批片段：${corpus.fragments.length / processing.batchCount}`,
  `- 增强流水线池化中位数：${processing.pooledEnhancedMedianMs} ms`,
  `- 同轮常规解析基线（htmlparser2 完整解析 + 单轮解码）池化中位数：${processing.pooledBaselineMedianMs} ms`,
  `- 池化倍数：${processing.pooledRatio}×（界限 ≤ 2×）`,
  `- 逐轮中位数倍数中位数：${processing.medianRoundRatio}×；单批次最大倍数：${processing.maxBatchRatio}×`,
  `- 判定：${processing.pass ? "PASS" : "FAIL"}`,
  "",
  "| 来源批次 | 片段数 | 增强中位数 ms | 基线中位数 ms | 倍数 |",
  "|---|---:|---:|---:|---:|",
  ...processing.batches.map((batch) =>
    `| ${batch.batchId} | ${batch.fragmentCount} | ${batch.enhancedMedianMs} | ${batch.baselineMedianMs} | ${batch.ratio}× |`,
  ),
  "",
  "## 三倍片段量浏览器内存",
  "",
  "| 档位 | 视口 | 带宽 | 片段数 | 进程树峰值 RSS MB | 结束 RSS MB | 采样数 |",
  "|---|---|---|---:|---:|---:|---:|",
  ...memoryResults.map((item) =>
    `| ${item.label} | ${item.viewport} | ${item.bandwidth} | ${item.fragmentCount} | ${item.peakRssMb} | ${item.finalRssMb} | ${item.sampleCount} |`,
  ),
  "",
  `- 片段量增幅：${(fragmentGrowthRatio * 100).toFixed(1)}%（2 倍增量，即 1×→3×）`,
  `- 峰值内存增幅：${(memoryGrowthRatio * 100).toFixed(2)}%`,
  `- 增幅弹性：${growthElasticity.toFixed(3)}（界限 ≤ 1.5）`,
  `- 判定：${memoryPass ? "PASS" : "FAIL"}`,
  "",
  `## 总判定：${pass ? "PASS" : "FAIL"}`,
  "",
].join("\n");
writeText(pathFromRoot("artifacts/benchmark.md"), markdown);

console.log(
  `benchmark: processingRatio=${processing.pooledRatio}x pass=${processing.pass}; memoryElasticity=${growthElasticity.toFixed(3)} pass=${memoryPass}; basePeak=${baseMemory.peakRssMb}MB triplePeak=${tripleMemory.peakRssMb}MB`,
);
if (!pass) {
  process.exitCode = 1;
}
