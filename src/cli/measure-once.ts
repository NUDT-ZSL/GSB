import { runPerDeclarationBenchmark } from '../core/perf.js';
import { loadBatch } from '../core/io.js';

const batchName = process.argv.find((arg) => arg.startsWith('--batch='))?.split('=')[1] ?? 'base';
const batch = loadBatch(batchName);
const report = runPerDeclarationBenchmark(batch, batchName, { warmupPasses: 5, timedPasses: 3 });
process.stdout.write(`${JSON.stringify({
  batch: batchName,
  count: report.declarationCount,
  p95Ms: report.p95Ms,
  maxMs: report.maxMs,
  p50Ms: report.p50Ms,
  meanMs: report.meanMs,
  peakRssMiB: report.peakRssMiB,
  rssMiB: report.currentRssMiB,
})}\n`);
