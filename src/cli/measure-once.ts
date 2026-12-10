import { readFileSync } from 'node:fs';
import { processBatch } from '../core/pipeline.js';
import type { FragmentBatch } from '../core/types.js';

const scaleValue = process.argv.find((arg) => arg.startsWith('--scale='))?.split('=')[1] ?? '400';
const scale = scaleValue === '1200' || scaleValue === '3' ? '1200' : '400';
const batch = JSON.parse(readFileSync(`corpus/genealogy-batch-${scale}.json`, 'utf8')) as FragmentBatch;
const started = performance.now();
const result = processBatch(batch);
const elapsedMs = performance.now() - started;
const memory = process.memoryUsage();
console.log(JSON.stringify({
  scale: Number(scale === '1200' ? 1200 : 400),
  total: result.total,
  accepted: result.acceptedCount,
  rejected: result.rejectedCount,
  elapsedMs: Number(elapsedMs.toFixed(3)),
  rssMiB: Number((memory.rss / 1024 / 1024).toFixed(2)),
  peakRssMiB: Number((process.resourceUsage().maxRSS / 1024).toFixed(2)),
  heapUsedMiB: Number((memory.heapUsed / 1024 / 1024).toFixed(2)),
}));
