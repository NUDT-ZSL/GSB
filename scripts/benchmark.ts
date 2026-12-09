import { spawn } from "node:child_process";
import {
  mkdir,
  readFile,
  rm,
  writeFile,
} from "node:fs/promises";
import { resolve } from "node:path";
import type {
  FragmentDecision,
  ReferenceDecision,
} from "../src/types.js";
import {
  compareReferences,
} from "../src/validator.js";
import {
  readJsonl,
  round,
} from "../src/util.js";

const ROOT = process.cwd();
const BENCH_DIR = resolve(ROOT, "work/bench");
const TOOL = resolve(ROOT, "tooling-build/measure-batch.mjs");
const BATCH_INPUT = resolve(ROOT, "corpus/fragments.batch3000.jsonl");
const SCALE4_INPUT = resolve(ROOT, "corpus/fragments.batch12000.jsonl");
const BATCH_REFERENCE = resolve(ROOT, "reference/structure.batch3000.jsonl");
const ARTIFACTS_DIR = resolve(ROOT, "artifacts");

interface MeasureResult {
  input: string;
  output: string;
  fragments: number;
  p95Ms: number;
  p50Ms: number;
  p99Ms: number;
  maxMs: number;
  totalElapsedMs: number;
  baselineRssMiB: number;
  peakRssMiB: number;
  heapUsedPeakMiB: number;
  outputBytes: number;
}

interface ProcessRun {
  processWallMs: number;
  result: MeasureResult;
}

async function runMeasure(
  input: string,
  output: string,
  resultPath: string,
  registryInput?: string,
): Promise<ProcessRun> {
  const startedAt = performance.now();
  const exitCode = await new Promise<number>((resolvePromise, rejectPromise) => {
    const child = spawn(
      process.execPath,
      [
        "--max-old-space-size=96",
        TOOL,
        "--input",
        input,
        "--output",
        output,
        "--result",
        resultPath,
        ...(registryInput
          ? ["--registry-input", registryInput]
          : []),
      ],
      {
        cwd: ROOT,
        stdio: ["ignore", "pipe", "pipe"],
        env: { ...process.env, NODE_ENV: "production" },
      },
    );
    let stderr = "";
    child.stderr?.on("data", (chunk) => {
      stderr += String(chunk);
    });
    child.on("error", rejectPromise);
    child.on("exit", (code) => {
      if (code !== 0) {
        rejectPromise(
          new Error(
            `measure-batch exited with ${code}\n${stderr}`,
          ),
        );
      } else {
        resolvePromise(code ?? 0);
      }
    });
  });
  void exitCode;
  const processWallMs = performance.now() - startedAt;
  const result = JSON.parse(
    await readFile(resultPath, "utf8"),
  ) as MeasureResult;
  return { processWallMs: round(processWallMs, 3), result };
}

async function splitIntoShards(parts: number): Promise<string[]> {
  const lines = (await readFile(BATCH_INPUT, "utf8"))
    .split("\n")
    .filter((line) => line.trim().length > 0);
  const shardPaths: string[] = [];
  for (let shard = 0; shard < parts; shard += 1) {
    const start = Math.floor((shard * lines.length) / parts);
    const end = Math.floor(((shard + 1) * lines.length) / parts);
    const path = resolve(BENCH_DIR, `shard-${shard}.jsonl`);
    await writeFile(
      path,
      `${lines.slice(start, end).join("\n")}\n`,
      "utf8",
    );
    shardPaths.push(path);
  }
  return shardPaths;
}

async function main(): Promise<void> {
  await rm(BENCH_DIR, { recursive: true, force: true });
  await mkdir(BENCH_DIR, { recursive: true });
  await mkdir(ARTIFACTS_DIR, { recursive: true });

  const single = await runMeasure(
    BATCH_INPUT,
    resolve(BENCH_DIR, "single-3000.jsonl"),
    resolve(BENCH_DIR, "single-3000-result.json"),
  );
  const scaleFour = await runMeasure(
    SCALE4_INPUT,
    resolve(BENCH_DIR, "scale-12000.jsonl"),
    resolve(BENCH_DIR, "scale-12000-result.json"),
  );
  const singleDecisions = await readJsonl<FragmentDecision>(
    single.result.output,
  );
  const reference = await readJsonl<ReferenceDecision>(BATCH_REFERENCE);
  const singleDifferences = compareReferences(singleDecisions, reference);

  const splitStartedAt = performance.now();
  const shardPaths = await splitIntoShards(4);
  const splitMs = performance.now() - splitStartedAt;
  const parallelStartedAt = performance.now();
  const workers = await Promise.all(
    shardPaths.map((shard, index) =>
      runMeasure(
        shard,
        resolve(BENCH_DIR, `parallel-${index}.jsonl`),
        resolve(BENCH_DIR, `parallel-${index}-result.json`),
        BATCH_INPUT,
      ),
    ),
  );
  const workerWallMs = performance.now() - parallelStartedAt;
  const parallelWallMs = splitMs + workerWallMs;
  const parallelDecisions: FragmentDecision[] = [];
  for (let index = 0; index < shardPaths.length; index += 1) {
    parallelDecisions.push(
      ...(await readJsonl<FragmentDecision>(
        resolve(BENCH_DIR, `parallel-${index}.jsonl`),
      )),
    );
  }
  const parallelDifferences = compareReferences(
    parallelDecisions,
    reference,
  );
  const aggregateWorkerPeakRssMiB = workers.reduce(
    (sum, worker) => sum + worker.result.peakRssMiB,
    0,
  );
  const p95GrowthRatio =
    single.result.p95Ms === 0
      ? 0
      : scaleFour.result.p95Ms / single.result.p95Ms;
  const memoryGrowthRatio =
    single.result.peakRssMiB === 0
      ? 0
      : scaleFour.result.peakRssMiB / single.result.peakRssMiB;
  const concurrencyWallRatio =
    single.processWallMs === 0
      ? 0
      : parallelWallMs / single.processWallMs;
  const report = {
    generatedAt: new Date().toISOString(),
    environment: {
      node: process.version,
      platform: process.platform,
      architecture: process.arch,
      singleProcessHeapLimit: "96 MiB",
    },
    baseline: {
      fragments: single.result.fragments,
      p95Ms: single.result.p95Ms,
      p50Ms: single.result.p50Ms,
      p99Ms: single.result.p99Ms,
      maxMs: single.result.maxMs,
      totalElapsedMs: single.result.totalElapsedMs,
      processWallMs: single.processWallMs,
      peakRssMiB: single.result.peakRssMiB,
      heapUsedPeakMiB: single.result.heapUsedPeakMiB,
      outputBytes: single.result.outputBytes,
      structuralDifferences: singleDifferences.differences.length,
    },
    scaleFour: {
      fragments: scaleFour.result.fragments,
      p95Ms: scaleFour.result.p95Ms,
      p50Ms: scaleFour.result.p50Ms,
      p99Ms: scaleFour.result.p99Ms,
      maxMs: scaleFour.result.maxMs,
      totalElapsedMs: scaleFour.result.totalElapsedMs,
      processWallMs: scaleFour.processWallMs,
      peakRssMiB: scaleFour.result.peakRssMiB,
      heapUsedPeakMiB: scaleFour.result.heapUsedPeakMiB,
      outputBytes: scaleFour.result.outputBytes,
      p95GrowthRatio: round(p95GrowthRatio, 4),
      memoryGrowthRatio: round(memoryGrowthRatio, 4),
    },
    concurrency: {
      processes: 4,
      fragments: parallelDecisions.length,
      splitMs: round(splitMs, 3),
      workerWallMs: round(workerWallMs, 3),
      totalWallMs: round(parallelWallMs, 3),
      singleWallMs: single.processWallMs,
      wallRatio: round(concurrencyWallRatio, 4),
      structuralDifferences: parallelDifferences.differences.length,
      perWorkerPeakRssMiB: workers.map((worker) =>
        worker.result.peakRssMiB,
      ),
      aggregateWorkerPeakRssMiB: round(aggregateWorkerPeakRssMiB, 3),
      perWorkerP95Ms: workers.map((worker) => worker.result.p95Ms),
    },
    limits: {
      singleFragmentP95Ms: 12,
      scaleFourP95GrowthRatio: 1.7,
      peakRssMiB: 192,
      scaleFourMemoryGrowthRatio: 1.8,
      concurrencyWallRatio: 2,
      structuralDifferences: 0,
    },
    verdict: {
      p95WithinLimit: single.result.p95Ms <= 12,
      scaleFourP95GrowthWithinLimit: p95GrowthRatio <= 1.7,
      peakRssWithinLimit:
        single.result.peakRssMiB <= 192 &&
        scaleFour.result.peakRssMiB <= 192,
      scaleFourMemoryGrowthWithinLimit: memoryGrowthRatio <= 1.8,
      concurrencyWallWithinLimit: concurrencyWallRatio <= 2,
      concurrencyStructuralDifferencesZero:
        parallelDifferences.differences.length === 0,
      concurrencyFragmentsComplete:
        parallelDecisions.length === reference.length,
    },
  };
  const checks = Object.values(report.verdict);
  const passed = checks.filter(Boolean).length;
  await writeFile(
    resolve(ARTIFACTS_DIR, "performance-report.json"),
    `${JSON.stringify(report, null, 2)}\n`,
    "utf8",
  );
  await writeFile(
    resolve(ARTIFACTS_DIR, "performance-report.md"),
    `# 批量与并发基准\n\n- 3000 片段 p95: ${single.result.p95Ms} ms（上限 12 ms）\n- 12000 片段 p95: ${scaleFour.result.p95Ms} ms，倍率 ${round(p95GrowthRatio, 4)}（上限 1.70）\n- 峰值 RSS: ${single.result.peakRssMiB} / ${scaleFour.result.peakRssMiB} MiB，倍率 ${round(memoryGrowthRatio, 4)}（上限 192 MiB / 1.80）\n- 4 进程总时延: ${round(parallelWallMs, 3)} ms，相对单进程 ${single.processWallMs} ms 的倍率 ${round(concurrencyWallRatio, 4)}（上限 2.0）\n- 4 进程差异片段: ${parallelDifferences.differences.length}\n- 通过: ${passed}/${checks.length}\n`,
    "utf8",
  );
  process.stdout.write(
    `${JSON.stringify(
      {
        baselineP95Ms: single.result.p95Ms,
        scaleFourP95Ms: scaleFour.result.p95Ms,
        p95GrowthRatio: round(p95GrowthRatio, 4),
        baselinePeakRssMiB: single.result.peakRssMiB,
        scaleFourPeakRssMiB: scaleFour.result.peakRssMiB,
        memoryGrowthRatio: round(memoryGrowthRatio, 4),
        concurrencyWallRatio: round(concurrencyWallRatio, 4),
        concurrencyDifferences:
          parallelDifferences.differences.length,
        checks: `${passed}/${checks.length}`,
      },
      null,
      2,
    )}\n`,
  );
  if (passed !== checks.length) {
    process.exitCode = 1;
  }
}

await main();
