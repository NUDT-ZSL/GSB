import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { adjudicateBatch } from '../src/core/admission.js';
import { baseFragments } from '../src/generated/corpus.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const report = adjudicateBatch(baseFragments, 'base');

const serializableReport = {
  ...report,
  results: report.results.map((result) => ({
    id: result.id,
    decision: result.decision,
    durationMs: Number(result.durationMs.toFixed(3)),
    visibleTextLength: result.visibleText.length,
    boundarySignature: result.boundarySignature,
    issues: result.issues,
  })),
};

mkdirSync(join(root, 'artifacts'), { recursive: true });
writeFileSync(join(root, 'artifacts', 'admission-report.json'), `${JSON.stringify(serializableReport, null, 2)}\n`, 'utf8');

console.log(JSON.stringify({
  total: report.total,
  public: report.publicCount,
  return: report.returnCount,
  legalRejected: report.legalRejected,
  suspiciousReleased: report.suspiciousReleased,
  categoryCounts: report.categoryCounts,
  durationMs: Number(report.durationMs.toFixed(3)),
  reportPath: 'artifacts/admission-report.json',
}, null, 2));

for (const result of report.results) {
  const locations = result.issues
    .map((issue) => `${issue.category}@${issue.position.start}-${issue.position.end}:${issue.code}`)
    .join('; ');
  console.log(`${result.id}\t${result.decision}\t${result.issues.length}\t${locations}`);
}

if (report.legalRejected > 0 || report.suspiciousReleased > 0) {
  process.exitCode = 1;
}
