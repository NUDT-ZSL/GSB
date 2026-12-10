import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { processCsv } from '../dist-core/core.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const LIMIT_P95_MS = 12;
const LIMIT_MAX_MS = 40;
const LIMIT_RSS_MIB = 96;

function measureDataset(file, label) {
  const text = readFileSync(join(ROOT, file), 'utf8');
  const batch = processCsv(text, file);
  return { label, file, batch };
}

const warm50 = measureDataset('public/data/tensile_records_50.csv', '50');
const main = measureDataset('public/data/tensile_records_500.csv', '500');

// 再跑 20 轮，观察同批重复处理的稳定性与尾部。
const rounds = [];
for (let round = 0; round < 20; round += 1) {
  const started = performance.now();
  const repeated = processCsv(readFileSync(join(ROOT, 'public/data/tensile_records_500.csv'), 'utf8'), 'repeat');
  rounds.push({ round, totalMs: performance.now() - started, p95Ms: repeated.timing.p95Ms, maxMs: repeated.timing.maxMs });
}

const memProbe = spawnSync(process.execPath, [join(ROOT, 'scripts/measure-mem.mjs')], {
  cwd: ROOT,
  encoding: 'utf8',
  env: { ...process.env, MEM_ROUNDS: '1' },
});
if (memProbe.status !== 0) {
  console.error(memProbe.stderr);
  throw new Error('内存探针执行失败');
}
const memoryProbe = JSON.parse(memProbe.stdout.trim().split('\n').pop());
const maxRssMiB = memoryProbe.maxRssMiB;
const memory = { rss: memoryProbe.rssMiB * 1024 * 1024, heapUsed: memoryProbe.heapUsedMiB * 1024 * 1024, heapTotal: memoryProbe.heapTotalMiB * 1024 * 1024 };

const report = {
  generatedAt: new Date().toISOString(),
  node: process.version,
  dataset500: {
    total: main.batch.records.length,
    pass: main.batch.passCount,
    quarantine: main.batch.quarantineCount,
    categoryCounts: main.batch.categoryCounts,
    timing: main.batch.timing,
    auditTotal: main.batch.auditTotal,
    auditReturned: main.batch.auditEntries.length,
    auditCap: main.batch.auditCap,
  },
  dataset50: {
    total: warm50.batch.records.length,
    pass: warm50.batch.passCount,
    quarantine: warm50.batch.quarantineCount,
    timing: warm50.batch.timing,
  },
  repeatRounds: rounds,
  memory: {
    measurement: 'fresh node process running one 500-record batch',
    maxRssMiB: memoryProbe.maxRssMiB,
    rssMiB: memoryProbe.rssMiB,
    heapUsedMiB: memoryProbe.heapUsedMiB,
    heapTotalMiB: memoryProbe.heapTotalMiB,
  },
  limits: { p95Ms: LIMIT_P95_MS, maxMs: LIMIT_MAX_MS, maxRssMiB: LIMIT_RSS_MIB },
};

const failures = [];
if (main.batch.timing.p95Ms > LIMIT_P95_MS) failures.push(`p95 ${main.batch.timing.p95Ms.toFixed(3)}ms > ${LIMIT_P95_MS}ms`);
if (main.batch.timing.maxMs > LIMIT_MAX_MS) failures.push(`max ${main.batch.timing.maxMs.toFixed(3)}ms > ${LIMIT_MAX_MS}ms`);
if (maxRssMiB > LIMIT_RSS_MIB) failures.push(`maxRSS ${maxRssMiB.toFixed(1)}MiB > ${LIMIT_RSS_MIB}MiB`);

mkdirSync(join(ROOT, 'artifacts'), { recursive: true });
writeFileSync(join(ROOT, 'artifacts/bench-500.json'), JSON.stringify(report, null, 2) + '\n', 'utf8');

console.log('[bench] 500 条逐记录时延(ms)', {
  mean: main.batch.timing.meanMs.toFixed(4),
  p95: main.batch.timing.p95Ms.toFixed(4),
  p99: main.batch.timing.p99Ms.toFixed(4),
  max: main.batch.timing.maxMs.toFixed(4),
});
console.log('[bench] 结论计数', { pass: main.batch.passCount, quarantine: main.batch.quarantineCount, categories: main.batch.categoryCounts });
console.log('[bench] 内存', report.memory);
console.log('[bench] 20 轮整批总耗时范围', {
  min: Math.min(...rounds.map((r) => r.totalMs)).toFixed(2),
  max: Math.max(...rounds.map((r) => r.totalMs)).toFixed(2),
});
if (failures.length > 0) {
  console.error('[bench] 未达标：', failures.join('；'));
  process.exit(1);
}
console.log('[bench] 时延与内存界限全部满足');
