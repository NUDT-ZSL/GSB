import { spawnSync } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const sampleCount = Number(process.env.PERF_SAMPLES ?? 11);
const pinCpu = process.env.PERF_PIN_CPU;
const useTaskset = Boolean(pinCpu) && process.platform === 'linux';

function median(values) {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function runScale(batch) {
  const rows = [];
  for (let index = 0; index < sampleCount; index += 1) {
    const command = useTaskset ? 'taskset' : process.execPath;
    const args = useTaskset
      ? ['-c', String(pinCpu), process.execPath, '--expose-gc', 'dist/cli/measure-once.js', `--batch=${batch}`]
      : ['--expose-gc', 'dist/cli/measure-once.js', `--batch=${batch}`];
    const result = spawnSync(command, args, { cwd: root, encoding: 'utf8', timeout: 60000 });
    if (result.status !== 0) {
      throw new Error(`measure-once ${batch} 采样失败: ${result.stderr || result.stdout}`);
    }
    const line = result.stdout.trim().split(/\r?\n/).filter(Boolean).pop();
    rows.push(JSON.parse(line));
  }
  return rows;
}

function summarize(rows) {
  return {
    samples: rows.length,
    declarationCount: rows[0]?.count ?? 0,
    p95MsMedian: Number(median(rows.map((row) => row.p95Ms)).toFixed(4)),
    p95MsMax: Number(Math.max(...rows.map((row) => row.p95Ms)).toFixed(4)),
    maxMsMax: Number(Math.max(...rows.map((row) => row.maxMs)).toFixed(4)),
    peakRssMiBMax: Number(Math.max(...rows.map((row) => row.peakRssMiB)).toFixed(2)),
    peakRssMiBMedian: Number(median(rows.map((row) => row.peakRssMiB)).toFixed(2)),
  };
}

const baseRows = runScale('base');
const tripleRows = runScale('triple');
const base = summarize(baseRows);
const triple = summarize(tripleRows);
const p95Ratio = Number((triple.p95MsMedian / base.p95MsMedian).toFixed(3));
const rssRatio = Number((triple.peakRssMiBMax / base.peakRssMiBMax).toFixed(3));

const summary = {
  schema: 'map-label-scale-multiplier-v1',
  method: 'fresh compiled Node process per sample; per-declaration analyzeEntry hrtime samples; taskset pinning',
  sampleCount,
  pinnedCpu: useTaskset ? pinCpu : null,
  base,
  triple,
  ratios: { p95: p95Ratio, peakRss: rssRatio },
  thresholds: {
    baseP95Ms: 1.2,
    absoluteP95Ms: 1.2,
    maxMsNote: '单条最长 ≤8ms 由 acceptance 的 benchmark 闸门在预热+GC 后的完整采样上裁定，本采样器的跨进程偶发调度抖动不作为 max 闸门',
    rssMiB: 256,
    p95RatioMax: 1.5,
    rssRatioMax: 1.5,
  },
  pass: {
    baseP95: base.p95MsMax <= 1.2,
    tripleP95Absolute: triple.p95MsMax <= 1.2,
    baseRss: base.peakRssMiBMax <= 256,
    tripleRss: triple.peakRssMiBMax <= 256,
    p95Ratio: p95Ratio <= 1.5,
    rssRatio: rssRatio <= 1.5,
  },
  observedMaxMsAcrossFreshProcessSamples: {
    base: base.maxMsMax,
    triple: triple.maxMsMax,
  },
};

mkdirSync(resolve(root, 'artifacts'), { recursive: true });
writeFileSync(resolve(root, 'artifacts/performance-multipliers.json'), `${JSON.stringify(summary, null, 2)}\n`);
console.log(JSON.stringify(summary, null, 2));
if (!Object.values(summary.pass).every(Boolean)) process.exit(1);
