import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { auditEntries, auditEntry } from '../src/core/audit.js';
import type { BankEntry, CorpusFile } from '../src/core/types.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const corpusPath = join(root, 'data/oracle/math-corpus-240.json');
const corpus = JSON.parse(readFileSync(corpusPath, 'utf8')) as CorpusFile;
const entries = corpus.entries as BankEntry[];

function percentile(sorted: number[], ratio: number): number {
  const index = Math.min(sorted.length - 1, Math.ceil(sorted.length * ratio) - 1);
  return sorted[index] ?? 0;
}

auditEntries(entries);

const samplesMs: number[] = [];
const startedAt = performance.now();
for (const entry of entries) {
  const start = performance.now();
  const result = auditEntry(entry);
  if (result.verdict === 'accepted' && !result.model) throw new Error(`采信条目缺少渲染模型：${entry.id}`);
  samplesMs.push(performance.now() - start);
}
const batchMs = performance.now() - startedAt;
const sorted = [...samplesMs].sort((left, right) => left - right);
const stats = {
  count: entries.length,
  batchMs: Number(batchMs.toFixed(3)),
  p50Ms: Number(percentile(sorted, 0.5).toFixed(4)),
  p95Ms: Number(percentile(sorted, 0.95).toFixed(4)),
  p99Ms: Number(percentile(sorted, 0.99).toFixed(4)),
  maxMs: Number((sorted[sorted.length - 1] ?? 0).toFixed(4)),
  meanMs: Number((samplesMs.reduce((sum, value) => sum + value, 0) / samplesMs.length).toFixed(4)),
  nodeRssMiB: Number((process.memoryUsage().rss / 1024 / 1024).toFixed(2)),
  thresholds: { p95Ms: 40, maxMs: 180, nodeRssMiB: 512 },
  pass: false,
};
stats.pass = stats.p95Ms <= 40 && stats.maxMs <= 180 && stats.nodeRssMiB <= 512;

mkdirSync(join(root, 'artifacts'), { recursive: true });
writeFileSync(join(root, 'artifacts/core-bench.json'), `${JSON.stringify(stats, null, 2)}\n`, 'utf8');
console.log('[bench-core]', JSON.stringify(stats, null, 2));
if (!stats.pass) process.exit(1);
