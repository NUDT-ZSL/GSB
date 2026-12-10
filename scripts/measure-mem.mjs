import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { processCsv } from '../dist-core/core.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const rounds = Number(process.env.MEM_ROUNDS ?? 1);

let batch;
for (let round = 0; round < rounds; round += 1) {
  const text = readFileSync(join(ROOT, 'public/data/tensile_records_500.csv'), 'utf8');
  batch = processCsv(text, 'tensile_records_500.csv');
}

const memory = process.memoryUsage();
const maxRssKb = process.resourceUsage().maxRSS;
console.log(JSON.stringify({
  rounds,
  records: batch.records.length,
  maxRssMiB: Number((maxRssKb / 1024).toFixed(2)),
  rssMiB: Number((memory.rss / 1024 / 1024).toFixed(2)),
  heapUsedMiB: Number((memory.heapUsed / 1024 / 1024).toFixed(2)),
  heapTotalMiB: Number((memory.heapTotal / 1024 / 1024).toFixed(2)),
}));
