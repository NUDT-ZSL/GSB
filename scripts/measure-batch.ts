import { createReadStream, createWriteStream } from "node:fs";
import { readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { createInterface } from "node:readline";
import type {
  FragmentDecision,
  PosterFragment,
} from "../src/types.js";
import { analyzeFragment } from "../src/validator.js";
import { percentile, round } from "../src/util.js";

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

function argument(name: string): string | undefined {
  const index = process.argv.indexOf(name);
  return index >= 0 ? process.argv[index + 1] : undefined;
}

async function targetRegistry(input: string): Promise<Set<string>> {
  const targets = new Set<string>();
  const reader = createInterface({
    input: createReadStream(input, { encoding: "utf8" }),
    crlfDelay: Infinity,
  });
  for await (const line of reader) {
    if (!line.trim()) {
      continue;
    }
    const fragment = JSON.parse(line) as PosterFragment;
    targets.add(fragment.id);
    for (const block of fragment.blocks) {
      targets.add(block.id);
    }
    for (const anchor of fragment.anchors) {
      targets.add(anchor.id);
    }
  }
  return targets;
}

async function peakRssMiB(): Promise<number> {
  try {
    const status = await readFile("/proc/self/status", "utf8");
    const match = /VmHWM:\s+(\d+)\s+kB/.exec(status);
    return match ? Number.parseInt(match[1] ?? "0", 10) / 1024 : 0;
  } catch {
    return process.memoryUsage().rss / 1024 / 1024;
  }
}

async function main(): Promise<void> {
  const input = argument("--input");
  const output = argument("--output");
  const resultPath = argument("--result");
  if (!input || !output) {
    throw new Error("Usage: measure-batch --input <jsonl> --output <jsonl>");
  }
  const registryInput = argument("--registry-input") ?? input;
  const startedAt = performance.now();
  const baselineRssMiB = process.memoryUsage().rss / 1024 / 1024;
  const targets = await targetRegistry(registryInput);
  const latencies: number[] = [];
  let fragments = 0;
  let heapUsedPeak = process.memoryUsage().heapUsed;
  const outputStream = createWriteStream(output, {
    flags: "w",
    highWaterMark: 64 * 1024,
  });
  const reader = createInterface({
    input: createReadStream(input, { encoding: "utf8" }),
    crlfDelay: Infinity,
  });
  for await (const line of reader) {
    if (!line.trim()) {
      continue;
    }
    const fragmentStartedAt = performance.now();
    const fragment = JSON.parse(line) as PosterFragment;
    const decision: FragmentDecision = analyzeFragment(fragment, targets);
    latencies.push(performance.now() - fragmentStartedAt);
    fragments += 1;
    if (
      fragments % 512 === 0 ||
      process.memoryUsage().heapUsed > heapUsedPeak
    ) {
      heapUsedPeak = Math.max(
        heapUsedPeak,
        process.memoryUsage().heapUsed,
      );
    }
    const canContinue = outputStream.write(
      `${JSON.stringify(decision)}\n`,
    );
    if (!canContinue) {
      await new Promise<void>((resolvePromise) =>
        outputStream.once("drain", resolvePromise),
      );
    }
  }
  await new Promise<void>((resolvePromise, rejectPromise) => {
    outputStream.end((error?: Error | null) =>
      error ? rejectPromise(error) : resolvePromise(),
    );
  });
  const outputMetadata = await readFile(output);
  const result: MeasureResult = {
    input,
    output,
    fragments,
    p95Ms: round(percentile(latencies, 0.95), 4),
    p50Ms: round(percentile(latencies, 0.5), 4),
    p99Ms: round(percentile(latencies, 0.99), 4),
    maxMs: round(Math.max(...latencies), 4),
    totalElapsedMs: round(performance.now() - startedAt, 3),
    baselineRssMiB: round(baselineRssMiB, 3),
    peakRssMiB: round(await peakRssMiB(), 3),
    heapUsedPeakMiB: round(heapUsedPeak / 1024 / 1024, 3),
    outputBytes: outputMetadata.byteLength,
  };
  if (resultPath) {
    await writeFile(
      resolve(resultPath),
      `${JSON.stringify(result, null, 2)}\n`,
      "utf8",
    );
  }
  process.stdout.write(`${JSON.stringify(result)}\n`);
}

await main();
