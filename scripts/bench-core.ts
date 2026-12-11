import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { adjudicateBatch, type RuntimeCorpusFile } from '../src/core/index.js';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
mkdirSync(join(ROOT, 'artifacts'), { recursive: true });

function load(profile: 'base' | 'triple'): RuntimeCorpusFile {
  return JSON.parse(readFileSync(join(ROOT, 'public', 'data', `${profile}.json`), 'utf8')) as RuntimeCorpusFile;
}

interface BenchRow {
  profile: string;
  total: number;
  runs: Array<{ p50Ms: number; p95Ms: number; maxMs: number; totalMs: number }>;
  p95Ms: number;
  maxMs: number;
  rssMiB: number;
  limitP95Ms: number;
  pass: boolean;
}

function run(profile: 'base' | 'triple'): BenchRow {
  const corpus = load(profile);
  const runs: BenchRow['runs'] = [];
  for (let iteration = 0; iteration < 6; iteration += 1) {
    const started = performance.now();
    const batch = adjudicateBatch(corpus.fragments, { profile });
    runs.push({
      p50Ms: Number(batch.p50Ms.toFixed(4)),
      p95Ms: Number(batch.p95Ms.toFixed(4)),
      maxMs: Number(batch.maxMs.toFixed(4)),
      totalMs: Number((performance.now() - started).toFixed(2)),
    });
  }
  const sortedP95 = runs.map((row) => row.p95Ms).sort((left, right) => left - right);
  const p95Ms = sortedP95[Math.floor(sortedP95.length / 2)] ?? 0;
  const maxMs = Math.max(...runs.map((row) => row.maxMs));
  const rssMiB = Number((process.memoryUsage().rss / 1024 / 1024).toFixed(2));
  const limitP95Ms = profile === 'base' ? 45 : 90;
  return {
    profile,
    total: corpus.count,
    runs,
    p95Ms,
    maxMs,
    rssMiB,
    limitP95Ms,
    pass: p95Ms <= limitP95Ms,
  };
}

const report = {
  generatedAt: new Date().toISOString(),
  node: process.version,
  platform: `${process.platform}/${process.arch}`,
  rows: [run('base'), run('triple')],
};
writeFileSync(join(ROOT, 'artifacts', 'core-bench.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
for (const row of report.rows) {
  console.log(
    `[bench] ${row.profile}: ${row.total} 条 p95=${row.p95Ms.toFixed(4)}ms ` +
      `max=${row.maxMs.toFixed(4)}ms rss=${row.rssMiB}MiB limit=${row.limitP95Ms}ms ${row.pass ? 'PASS' : 'FAIL'}`,
  );
}
if (!report.rows.every((row) => row.pass)) process.exitCode = 1;
