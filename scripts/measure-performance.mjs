import { spawnSync } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const sampleCount = Number(process.env.PERF_SAMPLES ?? 31);

function percentile(values, percent) {
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.floor((percent / 100) * (sorted.length - 1)));
  return Number(sorted[index].toFixed(3));
}

function runScale(scale) {
  const rows = [];
  for (let index = 0; index < sampleCount; index += 1) {
    const result = spawnSync(process.execPath, ['dist/src/cli/measure-once.js', `--scale=${scale}`], {
      cwd: root,
      encoding: 'utf8',
      timeout: 30000,
    });
    if (result.status !== 0) {
      throw new Error(`measure-once ${scale} failed: ${result.stderr || result.stdout}`);
    }
    const line = result.stdout.trim().split(/\r?\n/).filter(Boolean).pop();
    rows.push(JSON.parse(line));
  }
  return rows;
}

const baseRows = runScale(400);
const scaleRows = runScale(1200);
const summarize = (rows) => ({
  samples: rows.length,
  p50Ms: percentile(rows.map((row) => row.elapsedMs), 50),
  p95Ms: percentile(rows.map((row) => row.elapsedMs), 95),
  maxMs: Number(Math.max(...rows.map((row) => row.elapsedMs)).toFixed(3)),
  maxRssMiB: Number(Math.max(...rows.map((row) => row.peakRssMiB)).toFixed(2)),
  meanRssMiB: Number((rows.reduce((sum, row) => sum + row.rssMiB, 0) / rows.length).toFixed(2)),
});

const base = summarize(baseRows);
const scale = summarize(scaleRows);
const summary = {
  schema: 'genealogy-performance-summary-v1',
  method: 'fresh compiled process per sample; timing covers processBatch only after JSON load and module import',
  sampleCount,
  base400: base,
  scale1200: scale,
  ratios: {
    p95: Number((scale.p95Ms / base.p95Ms).toFixed(3)),
    maxRss: Number((scale.maxRssMiB / base.maxRssMiB).toFixed(3)),
  },
  thresholds: { baseP95Ms: 2500, baseRssMiB: 384, scaleTimeRatio: 2.5, scaleRssRatio: 1.5 },
  pass: {
    baseP95: base.p95Ms <= 2500,
    baseRss: base.maxRssMiB <= 384,
    scaleTimeRatio: scale.p95Ms / base.p95Ms <= 2.5,
    scaleRssRatio: scale.maxRssMiB / base.maxRssMiB <= 1.5,
  },
};

mkdirSync(resolve(root, 'artifacts'), { recursive: true });
writeFileSync(resolve(root, 'artifacts/performance-summary.json'), `${JSON.stringify(summary, null, 2)}\n`);
console.log(JSON.stringify(summary, null, 2));
if (!Object.values(summary.pass).every(Boolean)) process.exit(1);
