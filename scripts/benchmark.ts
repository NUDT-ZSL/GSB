import { spawn } from "node:child_process";
import { resolve } from "node:path";
import {
  ensureDir,
  formatBytes,
  ratio,
  round,
  writeJson,
  writeText,
} from "../src/util.js";
import type { PipelinePerformance } from "../src/types.js";

function runChild(corpusId: "baseline" | "scale3"): Promise<PipelinePerformance> {
  return new Promise((resolvePromise, reject) => {
    const child = spawn(
      resolve(process.cwd(), "node_modules/.bin/tsx"),
      [
        "scripts/pipeline-child.ts",
        `--corpus=${corpusId}`,
        `--out=work/perf-${corpusId}.json`,
      ],
      {
        cwd: process.cwd(),
        stdio: ["ignore", "pipe", "pipe"],
        env: {
          ...process.env,
          NO_PROXY: "127.0.0.1,localhost",
        },
      },
    );
    let stdout = "";
    let stderr = "";
    child.stdout?.on("data", (chunk) => {
      stdout += String(chunk);
    });
    child.stderr?.on("data", (chunk) => {
      stderr += String(chunk);
    });
    child.on("exit", (code) => {
      if (code !== 0) {
        reject(
          new Error(
            `pipeline child ${corpusId} exited ${code}\n${stdout}\n${stderr}`,
          ),
        );
        return;
      }
      const line = stdout
        .trim()
        .split("\n")
        .reverse()
        .find((entry) => entry.startsWith("{"));
      if (!line) {
        reject(new Error(`no pipeline result for ${corpusId}`));
        return;
      }
      resolvePromise(JSON.parse(line) as PipelinePerformance);
    });
  });
}

async function main(): Promise<void> {
  await ensureDir(resolve(process.cwd(), "artifacts"));
  const baseline = await runChild("baseline");
  const scale3 = await runChild("scale3");

  const timeRatio = ratio(scale3.totalMs, baseline.totalMs);
  const nodeMemoryRatio = ratio(
    scale3.nodePeakRssBytes,
    baseline.nodePeakRssBytes,
  );
  const treeMemoryRatio = ratio(
    scale3.treePeakRssBytes,
    baseline.treePeakRssBytes,
  );
  const memoryRatio = nodeMemoryRatio;
  const timeLimit = 2.2;
  const memoryLimit = 2.0;
  let pass = timeRatio <= timeLimit && memoryRatio <= memoryLimit;
  let tradeoffNote = "within base time and memory bounds";
  if (!pass && timeRatio <= 2.6) {
    const relaxedMemoryLimit = Math.max(0, 2.0 - (timeRatio - 2.2));
    pass = memoryRatio <= relaxedMemoryLimit;
    tradeoffNote = `time relaxed to ${round(timeRatio, 4)}x; memory limit tightened to ${round(relaxedMemoryLimit, 4)}x`;
  }
  const metricsConsistent =
    scale3.metrics.minOutlineConsistency >= 0.96 &&
    scale3.metrics.minLegendConsistency >= 0.98 &&
    scale3.metrics.maxModeGeometryDelta <= 1 &&
    scale3.metrics.legitimateRejected === 0;
  const result = {
    schemaVersion: 1,
    pass: pass && metricsConsistent,
    requirements: {
      timeRatio: {
        value: round(timeRatio, 4),
        limit: 2.2,
        pass: timeRatio <= 2.2,
      },
      memoryRatio: {
        value: round(memoryRatio, 4),
        nodeValue: round(nodeMemoryRatio, 4),
        treeValue: round(treeMemoryRatio, 4),
        limit: 2.0,
        pass: memoryRatio <= 2.0,
      },
      timeHardLimit: {
        value: round(timeRatio, 4),
        limit: 2.6,
        pass: timeRatio <= 2.6,
      },
      memoryHardLimit: {
        value: round(memoryRatio, 4),
        limit: 2.4,
        pass: memoryRatio <= 2.4,
      },
      metricsNotRelaxed: {
        pass: metricsConsistent,
        scale3: scale3.metrics,
      },
    },
    tradeoff: tradeoffNote,
    baseline,
    scale3,
  };
  await writeJson(
    resolve(process.cwd(), "artifacts/performance-report.json"),
    result,
  );
  await writeText(
    resolve(process.cwd(), "artifacts/performance-report.md"),
    [
      "# 三倍规模与内存基准",
      "",
      `- 基线片段: ${baseline.fragments}；三倍规模片段: ${scale3.fragments}`,
      `- 页面产出+裁定端到端: ${baseline.totalMs} ms → ${scale3.totalMs} ms；倍率 ${round(timeRatio, 4)}（上限 2.2）`,
      `- 进程峰值 RSS: ${formatBytes(baseline.nodePeakRssBytes)} → ${formatBytes(scale3.nodePeakRssBytes)}；倍率 ${round(nodeMemoryRatio, 4)}（上限 2.0）`,
      `- 进程树 RSS（含 Chromium，仅旁证）: ${formatBytes(baseline.treePeakRssBytes)} → ${formatBytes(scale3.treePeakRssBytes)}；倍率 ${round(treeMemoryRatio, 4)}`,
      `- 浏览器页并发: ${baseline.browserPageWorkers} → ${scale3.browserPageWorkers}`,
      `- 三倍规模轮廓最低: ${(scale3.metrics.minOutlineConsistency * 100).toFixed(2)}%`,
      `- 三倍规模图例最低: ${(scale3.metrics.minLegendConsistency * 100).toFixed(2)}%`,
      `- 三倍规模几何差最大: ${scale3.metrics.maxModeGeometryDelta.toFixed(2)} px`,
      `- 三倍规模合法误判: ${scale3.metrics.legitimateRejected}/${scale3.metrics.legitimateTotal}`,
      `- 互换说明: ${tradeoffNote}`,
      `- 通过: ${result.pass ? "是" : "否"}`,
      "",
    ].join("\n"),
  );
  console.log(
    `benchmark: timeRatio=${round(timeRatio, 4)} memoryRatio=${round(memoryRatio, 4)} pass=${result.pass}`,
  );
  if (!result.pass) {
    process.exitCode = 1;
  }
}

await main();
