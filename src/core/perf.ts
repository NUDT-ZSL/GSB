import { analyzeEntry, createContext, percentileMs } from './adjudicate.js';
import type { StyleBatchFile } from './types.js';

export interface PerDeclarationPerf {
  schema: 'map-label-per-declaration-perf-v1';
  batchName: string;
  declarationCount: number;
  warmupPasses: number;
  timedPasses: number;
  sampleCount: number;
  minMs: number;
  p50Ms: number;
  p95Ms: number;
  p99Ms: number;
  maxMs: number;
  meanMs: number;
  timedWallMs: number;
  peakRssMiB: number;
  currentRssMiB: number;
  thresholds: { p95Ms: number; maxMs: number; rssMiB: number };
  p95Pass: boolean;
  maxPass: boolean;
  rssPass: boolean;
}

export function runPerDeclarationBenchmark(
  batch: StyleBatchFile,
  batchName: string,
  options: { warmupPasses?: number; timedPasses?: number } = {},
): PerDeclarationPerf {
  const warmupPasses = options.warmupPasses ?? 5;
  const timedPasses = options.timedPasses ?? 3;
  const ctx = createContext(batch);

  for (let pass = 0; pass < warmupPasses; pass += 1) {
    for (const entry of ctx.entries) analyzeEntry(entry, ctx);
  }
  if (typeof globalThis.gc === 'function') globalThis.gc();

  const samples: number[] = [];
  const wallStart = performance.now();
  for (let pass = 0; pass < timedPasses; pass += 1) {
    for (const entry of ctx.entries) {
      const start = performance.now();
      analyzeEntry(entry, ctx);
      samples.push(performance.now() - start);
    }
  }
  const timedWallMs = performance.now() - wallStart;

  const sorted = [...samples].sort((a, b) => a - b);
  const mean = samples.reduce((sum, value) => sum + value, 0) / samples.length;
  const usage = process.resourceUsage();
  const peakRssMiB = usage.maxRSS / 1024;
  const currentRssMiB = process.memoryUsage().rss / (1024 * 1024);

  const p95Ms = percentileMs(samples, 95);
  const maxMs = sorted[sorted.length - 1] ?? 0;
  const thresholds = { p95Ms: 1.2, maxMs: 8, rssMiB: 256 };

  return {
    schema: 'map-label-per-declaration-perf-v1',
    batchName,
    declarationCount: ctx.entries.length,
    warmupPasses,
    timedPasses,
    sampleCount: samples.length,
    minMs: Number((sorted[0] ?? 0).toFixed(4)),
    p50Ms: Number(percentileMs(samples, 50).toFixed(4)),
    p95Ms: Number(p95Ms.toFixed(4)),
    p99Ms: Number(percentileMs(samples, 99).toFixed(4)),
    maxMs: Number(maxMs.toFixed(4)),
    meanMs: Number(mean.toFixed(4)),
    timedWallMs: Number(timedWallMs.toFixed(2)),
    peakRssMiB: Number(peakRssMiB.toFixed(2)),
    currentRssMiB: Number(currentRssMiB.toFixed(2)),
    thresholds,
    p95Pass: p95Ms <= thresholds.p95Ms,
    maxPass: maxMs <= thresholds.maxMs,
    rssPass: peakRssMiB <= thresholds.rssMiB,
  };
}
