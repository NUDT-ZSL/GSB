import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { runPerDeclarationBenchmark } from '../core/perf.js';
import { loadBatch, projectRoot } from '../core/io.js';

const args = process.argv.slice(2);
const batchName = (args.find((arg) => arg.startsWith('--batch='))?.split('=')[1] ?? 'base');
const outArg = args.find((arg) => arg.startsWith('--out='))?.split('=')[1];
const warmup = Number(args.find((arg) => arg.startsWith('--warmup='))?.split('=')[1] ?? 5);
const passes = Number(args.find((arg) => arg.startsWith('--passes='))?.split('=')[1] ?? 3);

const batch = loadBatch(batchName);
const report = runPerDeclarationBenchmark(batch, batchName, { warmupPasses: warmup, timedPasses: passes });

const outPath = outArg
  ? resolve(process.cwd(), outArg)
  : resolve(projectRoot(), 'artifacts', `perf-${batchName}.json`);
mkdirSync(resolve(outPath, '..'), { recursive: true });
writeFileSync(outPath, `${JSON.stringify(report, null, 2)}\n`, 'utf8');
console.log(JSON.stringify(report, null, 2));

if (!report.p95Pass || !report.maxPass || !report.rssPass) {
  console.error(`性能门限未通过：p95=${report.p95Ms}ms（≤1.2） max=${report.maxMs}ms（≤8） RSS=${report.peakRssMiB}MiB（≤256）`);
  process.exit(1);
}
