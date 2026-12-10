import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { ParallelBatchRunner, recommendedWorkerCount } from '../core/parallel-pipeline.js';
import { assertPartition } from '../core/pipeline.js';
import type { FragmentBatch } from '../core/types.js';

const root = process.cwd();
const args = process.argv.slice(2);
const scaleArg = args.find((arg) => arg.startsWith('--scale='));
const iterationsArg = args.find((arg) => arg.startsWith('--iterations='));
const outArg = args.find((arg) => arg.startsWith('--out='));
const workersArg = args.find((arg) => arg.startsWith('--workers='));
const scaleValue = scaleArg?.split('=')[1] ?? '1';
const scale = scaleValue === '3' || scaleValue === '1200' ? 3 : 1;
const iterations = Number.parseInt(iterationsArg?.split('=')[1] ?? (scale === 1 ? '101' : '51'), 10);
const workers = Number.parseInt(workersArg?.split('=')[1] ?? String(recommendedWorkerCount(scale)), 10);
const suffix = scale === 3 ? '1200' : '400';
const batch = JSON.parse(readFileSync(resolve(root, `corpus/genealogy-batch-${suffix}.json`), 'utf8')) as FragmentBatch;

const runner = new ParallelBatchRunner(workers);
const warmup = 5;
for (let index = 0; index < warmup; index += 1) {
  const warmed = await runner.run(batch);
  assertPartition(warmed);
}
(globalThis as { gc?: () => void }).gc?.();

const durations: number[] = [];
const startedAt = performance.now();
for (let index = 0; index < iterations; index += 1) {
  const started = performance.now();
  const result = await runner.run(batch);
  assertPartition(result);
  durations.push(performance.now() - started);
  (globalThis as { gc?: () => void }).gc?.();
}
const wallMs = performance.now() - startedAt;
await runner.close();

const sorted = [...durations].sort((a, b) => a - b);
const percentile = (percent: number): number => {
  const rank = Math.ceil((percent / 100) * sorted.length) - 1;
  return sorted[Math.max(0, Math.min(sorted.length - 1, rank))];
};
const resource = process.resourceUsage();
const report = {
  schema: 'genealogy-benchmark-v1',
  mode: 'worker-parallel',
  workers,
  scale,
  fragmentCount: batch.fragments.length,
  iterations,
  warmup,
  p50Ms: Number(percentile(50).toFixed(3)),
  p95Ms: Number(percentile(95).toFixed(3)),
  p99Ms: Number(percentile(99).toFixed(3)),
  maxMs: Number(Math.max(...durations).toFixed(3)),
  meanMs: Number((durations.reduce((sum, value) => sum + value, 0) / durations.length).toFixed(3)),
  wallMs: Number(wallMs.toFixed(2)),
  peakRssMiB: Number((resource.maxRSS / 1024).toFixed(2)),
  currentRssMiB: Number((process.memoryUsage().rss / 1024 / 1024).toFixed(2)),
  thresholdP95Ms: 2500,
  thresholdRssMiB: 384,
  p95Pass: percentile(95) <= 2500,
  rssPass: resource.maxRSS / 1024 <= 384,
};

const json = JSON.stringify(report, null, 2);
if (outArg) {
  const outPath = resolve(root, outArg.split('=')[1]);
  mkdirSync(dirname(outPath), { recursive: true });
  writeFileSync(outPath, json, 'utf8');
}
console.log(json);
if (!report.p95Pass || !report.rssPass) process.exit(1);
