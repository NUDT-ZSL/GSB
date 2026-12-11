import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildCorpus } from './corpus-content.js';
import { adjudicateFragment } from '../src/core/security.js';
import { percentile } from '../src/core/location.js';
import type { Scale } from '../src/core/types.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
mkdirSync(resolve(root, 'artifacts'), { recursive: true });

interface BenchResult {
  profile: Scale;
  count: number;
  p95Ms: number;
  p99Ms: number;
  maxMs: number;
  meanMs: number;
  rssMiB: number;
}

function benchmarkProfile(profile: Scale): BenchResult {
  const corpus = buildCorpus(profile);
  for (const fragment of corpus.fragments.slice(0, 24)) adjudicateFragment(fragment);
  const samples: number[] = [];
  for (const fragment of corpus.fragments) {
    const started = performance.now();
    adjudicateFragment(fragment);
    samples.push(performance.now() - started);
  }
  const sorted = [...samples].sort((left, right) => left - right);
  return {
    profile,
    count: samples.length,
    p95Ms: Number(percentile(sorted, 0.95).toFixed(4)),
    p99Ms: Number(percentile(sorted, 0.99).toFixed(4)),
    maxMs: Number((sorted.at(-1) ?? 0).toFixed(4)),
    meanMs: Number((samples.reduce((sum, value) => sum + value, 0) / samples.length).toFixed(4)),
    rssMiB: Number((process.memoryUsage().rss / 1024 / 1024).toFixed(2)),
  };
}

const base = benchmarkProfile('base');
const triple = benchmarkProfile('triple');
const report = {
  generatedAt: new Date().toISOString(),
  limits: {
    baseP95Ms: 120,
    relaxedBaseP95Ms: 180,
    maxMs: 400,
    tripleP95Multiplier: 1.6,
    baseRssMiB: 420,
    relaxedRssMiB: 300,
    tripleRssMiB: 640,
  },
  base,
  triple,
  multipliers: {
    tripleP95OverBase: Number((triple.p95Ms / Math.max(base.p95Ms, 0.0001)).toFixed(3)),
    tripleMaxOverBase: Number((triple.maxMs / Math.max(base.maxMs, 0.0001)).toFixed(3)),
  },
  pass: base.p95Ms <= 120 && base.maxMs <= 400 && triple.p95Ms <= base.p95Ms * 1.6 && triple.maxMs <= 400,
};
writeFileSync(resolve(root, 'artifacts/core-bench.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
console.log(`[bench] base p95=${base.p95Ms}ms max=${base.maxMs}ms rss=${base.rssMiB}MiB`);
console.log(`[bench] triple p95=${triple.p95Ms}ms max=${triple.maxMs}ms ratio=${report.multipliers.tripleP95OverBase}x rss=${triple.rssMiB}MiB`);
if (!report.pass) process.exitCode = 1;
