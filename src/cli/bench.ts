import { mkdirSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createCorpusCase } from '../core/corpus-generator.js';
import { writeCorpusCase } from '../core/corpus-writer.js';
import { loadManifestFile, publishManifest } from '../core/publisher.js';

const repositoryRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const benchRoot = path.join(repositoryRoot, 'artifacts', 'bench');
const corpusRoot = path.join(benchRoot, 'corpus');
const releaseRoot = path.join(benchRoot, 'releases');
const iterations = Number(process.env.BENCH_ITERATIONS ?? 7);

interface ScaleMeasurement {
  key: string;
  resources: number;
  generations: number;
  samples: number[];
  medianMs: number;
  minMs: number;
  maxMs: number;
  timing: Record<string, number>;
}

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[middle]! : (sorted[middle - 1]! + sorted[middle]!) / 2;
}

rmSync(benchRoot, { recursive: true, force: true });
mkdirSync(corpusRoot, { recursive: true });

const scales = [
  { key: 'scale-40-g12', resources: 40, generations: 12 },
  { key: 'scale-400-g12', resources: 400, generations: 12 },
] as const;

const measurements: ScaleMeasurement[] = [];
for (const scale of scales) {
  const corpusCase = createCorpusCase(scale.key, { resources: scale.resources, generations: scale.generations });
  const manifestPath = await writeCorpusCase(corpusCase, corpusRoot);
  const loaded = await loadManifestFile(manifestPath);
  await publishManifest(loaded, { releaseRoot: path.join(releaseRoot, scale.key, 'warm') });

  const samples: number[] = [];
  let lastTiming: Record<string, number> = {};
  for (let run = 0; run < iterations; run += 1) {
    const result = await publishManifest(loaded, { releaseRoot: path.join(releaseRoot, scale.key, `run-${run}`) });
    samples.push(result.timing.totalMs);
    lastTiming = { ...result.timing };
  }
  measurements.push({
    key: scale.key,
    resources: scale.resources,
    generations: scale.generations,
    samples: samples.map((value) => Math.round(value * 1000) / 1000),
    medianMs: Math.round(median(samples) * 1000) / 1000,
    minMs: Math.round(Math.min(...samples) * 1000) / 1000,
    maxMs: Math.round(Math.max(...samples) * 1000) / 1000,
    timing: lastTiming,
  });
}

const [base, target] = measurements;
const medianRatio = target.medianMs / Math.max(base.medianMs, 1e-6);
const minRatio = target.minMs / Math.max(base.minMs, 1e-6);
const report = {
  schemaVersion: 1,
  generatedAt: new Date().toISOString(),
  iterations,
  thresholdRatioMax: 2.5,
  measurements,
  ratios: { median400To40: Math.round(medianRatio * 1000) / 1000, min400To40: Math.round(minRatio * 1000) / 1000 },
  pass: medianRatio <= 2.5,
};
mkdirSync(path.join(repositoryRoot, 'artifacts'), { recursive: true });
writeFileSync(path.join(repositoryRoot, 'artifacts', 'bench-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
console.log(JSON.stringify(report.ratios, null, 2));
for (const measurement of measurements) {
  console.log(`${measurement.key}: median=${measurement.medianMs}ms min=${measurement.minMs}ms max=${measurement.maxMs}ms`);
}
if (!report.pass) process.exitCode = 1;
