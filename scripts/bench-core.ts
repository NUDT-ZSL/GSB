import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { adjudicateFragment } from '../src/core/adjudicate.js';
import { percentile } from '../src/core/location.js';
import type { CorpusFile, Scale } from '../src/core/types.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const artifacts = resolve(root, 'artifacts');
mkdirSync(artifacts, { recursive: true });

function readCorpus(profile: Scale): CorpusFile {
  return JSON.parse(readFileSync(resolve(root, `public/data/fragments-${profile}.json`), 'utf8')) as CorpusFile;
}

function rssMiB(): number {
  return Number((process.memoryUsage().rss / 1024 / 1024).toFixed(2));
}

function heapMiB(): number {
  return Number((process.memoryUsage().heapUsed / 1024 / 1024).toFixed(2));
}

function measure(profile: Scale): {
  profile: Scale;
  total: number;
  passes: number;
  p95Ms: number;
  maxMs: number;
  rssMiB: number;
  heapUsedMiB: number;
  within120Ms: boolean;
  within60Ms: boolean;
  within384MiB: boolean;
  within512MiB: boolean;
} {
  const corpus = readCorpus(profile);
  const durations: number[] = [];
  const passes = 7;
  let checksum = 0;
  for (let pass = 0; pass < passes; pass += 1) {
    for (const fragment of corpus.fragments) {
      const started = performance.now();
      const result = adjudicateFragment(fragment);
      durations.push(performance.now() - started);
      checksum ^= Number.parseInt(result.fingerprint, 16);
    }
  }
  const p95Ms = Number(percentile(durations, 0.95).toFixed(4));
  const maxMs = Number(Math.max(...durations).toFixed(4));
  const rss = rssMiB();
  const heap = heapMiB();
  void checksum;
  return {
    profile,
    total: corpus.fragments.length,
    passes,
    p95Ms,
    maxMs,
    rssMiB: rss,
    heapUsedMiB: heap,
    within120Ms: p95Ms <= 120,
    within60Ms: p95Ms <= 60,
    within384MiB: rss <= 384,
    within512MiB: rss <= 512,
  };
}

const base = measure('base');
const triple = measure('triple');
const report = {
  generatedAt: new Date().toISOString(),
  node: process.version,
  platform: process.platform,
  base,
  triple,
  combinations: {
    '120ms/384MiB': base.p95Ms <= 120 && base.rssMiB <= 384 && triple.p95Ms <= 120 && triple.rssMiB <= 384,
    '60ms/512MiB': base.p95Ms <= 60 && base.rssMiB <= 512 && triple.p95Ms <= 60 && triple.rssMiB <= 512,
  },
};
writeFileSync(resolve(artifacts, 'core-bench.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
console.log(`[bench] base p95=${base.p95Ms}ms max=${base.maxMs}ms rss=${base.rssMiB}MiB`);
console.log(`[bench] triple p95=${triple.p95Ms}ms max=${triple.maxMs}ms rss=${triple.rssMiB}MiB`);
console.log(`[bench] combinations=${JSON.stringify(report.combinations)}`);
if (!report.combinations['120ms/384MiB']) {
  throw new Error('性能组合 120ms/384MiB 未达标');
}
