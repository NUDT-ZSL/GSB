import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';
import { buildViewArtifacts } from '../core/view-model.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const reports = buildViewArtifacts(root);
console.log(`public view built: 400 mismatches=${reports.baseReport.mismatchCount} falseRejects=${reports.baseReport.falseRejects.length} missed=${reports.baseReport.missedMutations.length}`);
console.log(`scale view built: 1200 mismatches=${reports.scaleReport.mismatchCount} falseRejects=${reports.scaleReport.falseRejects.length} missed=${reports.scaleReport.missedMutations.length}`);
if (reports.baseReport.mismatchCount || reports.scaleReport.mismatchCount || reports.baseReport.falseRejects.length > 2 || reports.scaleReport.falseRejects.length > 2 || reports.baseReport.missedMutations.length || reports.scaleReport.missedMutations.length) {
  process.exit(1);
}
