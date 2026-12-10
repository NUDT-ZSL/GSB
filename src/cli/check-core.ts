import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { processBatch, assertPartition } from '../core/pipeline.js';
import { compareBatchToReference } from '../core/compare.js';

const scale = process.argv.includes('--scale=1200') ? 3 : 1;
const suffix = scale === 3 ? '1200' : '400';
const root = resolve(process.cwd());
const batch = JSON.parse(readFileSync(resolve(root, `corpus/genealogy-batch-${suffix}.json`), 'utf8'));
const reference = JSON.parse(readFileSync(resolve(root, `corpus/genealogy-reference-${suffix}.json`), 'utf8'));
const manifest = JSON.parse(readFileSync(resolve(root, `corpus/genealogy-manifest-${suffix}.json`), 'utf8'));
const started = performance.now();
const result = processBatch(batch);
assertPartition(result);
const report = compareBatchToReference(result, reference, manifest);
const elapsed = performance.now() - started;
console.log(JSON.stringify({
  scale,
  total: result.total,
  elapsedMs: Number(elapsed.toFixed(2)),
  accepted: result.acceptedCount,
  rejected: result.rejectedCount,
  duplicateGroups: result.duplicateGroups.length,
  mismatchCount: report.mismatchCount,
  checkedLegal: report.checkedLegalFragments,
  falseRejects: report.falseRejects.length,
  missedMutations: report.missedMutations.length,
  firstMismatches: report.mismatches.slice(0, 20),
  falseRejectDetails: report.falseRejects.slice(0, 5),
  missedMutationDetails: report.missedMutations.slice(0, 20),
}, null, 2));
if (report.mismatchCount > 0 || report.falseRejects.length > 2 || report.missedMutations.length > 0) process.exit(1);
