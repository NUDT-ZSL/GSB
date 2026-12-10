import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { assertCompleteDecisions, auditEntries } from '../src/core/audit.js';
import type { EntryInput } from '../src/core/types.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const inputPath = process.argv[2] ? resolve(process.argv[2]) : join(root, 'data/oracle/math-corpus-240.json');
const outputPath = process.argv[3] ? resolve(process.argv[3]) : join(root, 'artifacts/audit-report.json');

const parsed = JSON.parse(readFileSync(inputPath, 'utf8')) as unknown;
const entries: EntryInput[] = Array.isArray(parsed)
  ? (parsed as EntryInput[])
  : parsed && typeof parsed === 'object' && Array.isArray((parsed as { entries?: unknown[] }).entries)
    ? ((parsed as { entries: EntryInput[] }).entries)
    : (() => {
        throw new Error('输入必须是条目数组，或包含 entries 数组的语料 JSON');
      })();

const results = auditEntries(entries);
assertCompleteDecisions(results);

const report = {
  generatedAt: new Date().toISOString(),
  inputPath,
  total: results.length,
  accepted: results.filter((result) => result.verdict === 'accepted').length,
  rejected: results.filter((result) => result.verdict === 'rejected').length,
  decisions: results.map((result) => ({
    id: result.id,
    verdict: result.verdict,
    auditMs: Number(result.auditMs.toFixed(4)),
    renderModelMs: Number(result.renderModelMs.toFixed(4)),
    issues: result.issues.map((issue) => ({
      code: issue.code,
      category: issue.category,
      message: issue.message,
      providerHint: issue.providerHint,
      evidence: issue.evidence,
      location: issue.location,
    })),
  })),
};

mkdirSync(dirname(outputPath), { recursive: true });
writeFileSync(outputPath, `${JSON.stringify(report, null, 2)}\n`, 'utf8');
console.log(`[audit] total=${report.total} accepted=${report.accepted} rejected=${report.rejected}`);
console.log(`[audit] report=${outputPath}`);
