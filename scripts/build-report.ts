import { writeFileSync, mkdirSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { snippets } from '../data/snippets';
import { linkedomDocument } from '../tests/unit/linkedom-adapter';
import { sanitizeSnippet } from '../src/sanitizer/sanitize';
import { AuditTrail, AUDIT_RECORD_CAP, pickStableSubset } from '../src/sanitizer/audit-trail';

const cwd = process.cwd();
const doc = linkedomDocument();
const trail = new AuditTrail(AUDIT_RECORD_CAP);

const results = snippets.map((snippet, index) => {
  const result = sanitizeSnippet(snippet, doc);
  trail.record({ kind: 'context-transition', at: index, detail: `${snippet.id}:all-contexts:${result.verdict}` });
  return { snippet, result };
});

const walk = (dir: string): string[] => {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    if (entry === '.request-log.ndjson' || entry.startsWith('.')) continue;
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...walk(full));
    else out.push(full);
  }
  return out;
};

const dist = join(cwd, 'dist');
const artifactFiles = walk(dist).map((file) => ({
  file: file.replace(`${dist}/`, ''),
  sha256: createHash('sha256').update(readFileSync(file)).digest('hex'),
  bytes: statSync(file).size,
}));

const legal = results.filter(({ snippet }) => snippet.expectSafe);
const injured = legal.filter(({ snippet, result }) => {
  const missing = snippet.mustRetain.filter((tag) => !result.retainedTags.includes(tag));
  const wholeRemoved = snippet.html.trim() !== '' && result.retainedText.trim() === '';
  return missing.length > 0 || wholeRemoved;
});

const durations = results.map(({ result }) => result.durationMs).sort((a, b) => a - b);
const p95 = durations[Math.ceil(durations.length * 0.95) - 1]!;

const report = {
  generatedAt: new Date().toISOString(),
  totals: {
    snippets: snippets.length,
    admitted: results.filter(({ result }) => result.verdict === 'admit').length,
    rejected: results.filter(({ result }) => result.verdict === 'reject').length,
    legal: legal.length,
    falseInjuryRate: Number((injured.length / legal.length).toFixed(4)),
  },
  performance: {
    p95SanitizeMs: Number(p95.toFixed(3)),
    maxSanitizeMs: Number(durations[durations.length - 1]!.toFixed(3)),
  },
  auditTrail: {
    cap: AUDIT_RECORD_CAP,
    subsetSize: pickStableSubset(snippets).length,
    subsetIds: pickStableSubset(snippets).map((s) => s.id),
    recorded: trail.size,
  },
  buildArtifacts: artifactFiles,
  debugExposure: {
    sourceMaps: artifactFiles.filter((f) => f.file.endsWith('.map')).length,
    sourceMappingUrls: artifactFiles
      .map((f) => readFileSync(join(dist, f.file), 'utf8'))
      .filter((content) => /\/\/[#@]\s*sourceMappingURL=/.test(content)).length,
  },
  verdicts: results.map(({ snippet, result }) => ({
    id: snippet.id,
    room: snippet.room,
    label: snippet.label,
    expected: snippet.expectSafe ? 'admit' : 'reject',
    verdict: result.verdict,
    consistent: (snippet.expectSafe ? 'admit' : 'reject') === result.verdict,
    retainedTags: result.retainedTags,
    reasons: result.findings
      .filter((f) => f.severity === 'danger')
      .map((f) => ({ category: f.category, location: f.offset >= 0 ? `${f.path}` : f.path, detail: f.detail, evidence: f.evidence })),
  })),
};

mkdirSync(join(cwd, 'artifacts'), { recursive: true });
const outPath = join(cwd, 'artifacts', 'verification-report.json');
writeFileSync(outPath, `${JSON.stringify(report, null, 2)}\n`, 'utf8');

const lines = [
  '片段核对报告',
  `总数 ${report.totals.snippets}｜准入 ${report.totals.admitted}｜退回 ${report.totals.rejected}`,
  `合法片段误伤率 ${(report.totals.falseInjuryRate * 100).toFixed(1)}%（上限 5%）`,
  `净化 p95 ${report.performance.p95SanitizeMs}ms｜最大 ${report.performance.maxSanitizeMs}ms`,
  `sourcemap ${report.debugExposure.sourceMaps}｜sourceMappingURL ${report.debugExposure.sourceMappingUrls}`,
  `审计环缓冲上限 ${report.auditTrail.cap}｜固定子集 ${report.auditTrail.subsetSize} 条`,
  '',
];
writeFileSync(join(cwd, 'artifacts', 'verification-report.txt'), `${lines.join('\n')}\n`, 'utf8');
console.log(lines.join('\n'));
