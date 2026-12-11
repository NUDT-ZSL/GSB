import { writeFileSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { adjudicateBatch } from '../core/adjudicate.js';
import { compareWithReference } from '../core/compare.js';
import { loadBatch, loadReference, projectRoot } from '../core/io.js';

const name = (process.argv.find((arg) => arg.startsWith('--batch='))?.split('=')[1] ?? 'base') as
  'base' | 'release' | 'edge-whitespace' | 'edge-single-valid' | 'edge-single-bad';

const batch = loadBatch(name);
const reference = loadReference(name);
const coveredIds = new Set(reference.records.map((record) => record.id));
const result = adjudicateBatch(batch, coveredIds);
const comparison = compareWithReference(result, reference);

mkdirSync(resolve(projectRoot(), 'artifacts'), { recursive: true });
writeFileSync(resolve(projectRoot(), `artifacts/adjudication-${name}.json`), `${JSON.stringify(result, null, 2)}\n`);
writeFileSync(resolve(projectRoot(), `artifacts/reference-comparison-${name}.json`), `${JSON.stringify(comparison, null, 2)}\n`);

console.log(JSON.stringify({
  name,
  total: result.total,
  effective: result.effectiveCount,
  ineffective: result.ineffectiveCount,
  reasonCounts: result.reasonCounts,
  verdict: result.verdict,
  tier: result.drawCostTier,
  costScore: result.costScore,
  covered: comparison.coveredCount,
  uncovered: comparison.uncoveredIds.length,
  normalizationMismatches: comparison.normalizationMismatchCount,
  statusMismatches: comparison.statusMismatches.length,
  reasonMismatches: comparison.reasonMismatches.length,
  traceMismatches: comparison.traceMismatches.length,
  allMismatches: comparison.mismatchCount,
  pass: comparison.pass,
  firstMismatches: comparison.mismatches.slice(0, 25),
}, null, 2));

if (!comparison.pass) process.exit(1);
