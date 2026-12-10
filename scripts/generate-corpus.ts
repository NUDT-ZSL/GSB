import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { assertCompleteDecisions, auditEntries, summarizeAudit } from '../src/core/audit.js';
import type { BankEntry, CorpusFile, RuntimeCorpusFile } from '../src/core/types.js';
import { buildFullCorpus, toRuntimeEntry } from './corpus-content.js';

const scriptDirectory = dirname(fileURLToPath(import.meta.url));
const root = join(scriptDirectory, '..');
const seed = 20261211;

function sha256Json(value: unknown): string {
  return createHash('sha256').update(JSON.stringify(value)).digest('hex');
}

function writeJson(relativePath: string, value: unknown): { bytes: number; sha256: string } {
  const absolutePath = join(root, relativePath);
  mkdirSync(dirname(absolutePath), { recursive: true });
  const body = `${JSON.stringify(value, null, 2)}\n`;
  writeFileSync(absolutePath, body, 'utf8');
  return { bytes: Buffer.byteLength(body, 'utf8'), sha256: createHash('sha256').update(body).digest('hex') };
}

function verifyProfile(profile: '060' | '240', entries: BankEntry[]): Record<string, number | string> {
  const results = auditEntries(entries);
  assertCompleteDecisions(results);
  const summary = summarizeAudit(entries, results);

  for (const [index, entry] of entries.entries()) {
    const result = results[index]!;
    if (result.verdict !== entry.oracle.verdict) {
      throw new Error(
        `${profile} 语料裁定与 Oracle 不一致：${entry.id} expected=${entry.oracle.verdict} actual=${result.verdict}\n${result.issues
          .map((issue) => `${issue.code}@${issue.location.start}:${issue.location.end} ${issue.message}`)
          .join('\n')}`,
      );
    }
    if (entry.oracle.expectedCode && !result.issues.some((issue) => issue.code === entry.oracle.expectedCode)) {
      throw new Error(`${profile} 语料未命中预期类别：${entry.id} ${entry.oracle.expectedCode}`);
    }
  }

  if (summary.legalRejected !== 0) {
    throw new Error(`${profile} 生成语料出现合法条目误退回：${summary.legalRejected}`);
  }
  if (summary.adversarialAccepted !== 0) {
    throw new Error(`${profile} 生成语料出现对抗条目放行：${summary.adversarialAccepted}`);
  }

  return {
    profile,
    total: summary.total,
    accepted: summary.accepted,
    rejected: summary.rejected,
    legalCount: summary.legalCount,
    legalRejected: summary.legalRejected,
    adversarialCount: summary.adversarialCount,
    adversarialAccepted: summary.adversarialAccepted,
    attributeIssues: summary.byCode.ATTRIBUTE_NAME,
    referenceIssues: summary.byCode.REFERENCE_DESTINATION,
    contentIssues: summary.byCode.CONTENT_DEGRADATION,
    fingerprint: summary.orderFingerprint,
  };
}

const fullCorpus = buildFullCorpus();
const profiles: Array<{ profile: '060' | '240'; entries: BankEntry[] }> = [
  { profile: '060', entries: fullCorpus.slice(0, 60) },
  { profile: '240', entries: fullCorpus },
];

const manifestProfiles: Array<Record<string, unknown>> = [];
const selfChecks: Record<string, Record<string, number | string>> = {};

for (const { profile, entries } of profiles) {
  selfChecks[profile] = verifyProfile(profile, entries);

  const oracleFile: CorpusFile = { profile, seed, entries };
  const runtimeFile: RuntimeCorpusFile = {
    profile,
    seed,
    entries: entries.map(toRuntimeEntry),
  };

  const oracleStats = writeJson(`data/oracle/math-corpus-${profile}.json`, oracleFile);
  const runtimeStats = writeJson(`public/data/entries-${profile}.json`, runtimeFile);

  const adversarialCounts = {
    attribute: entries.filter((entry) => entry.oracle.adversarial === 'attribute').length,
    reference: entries.filter((entry) => entry.oracle.adversarial === 'reference').length,
    degradation: entries.filter((entry) => entry.oracle.adversarial === 'degradation').length,
  };

  manifestProfiles.push({
    profile,
    count: entries.length,
    legal: entries.filter((entry) => entry.oracle.legal).length,
    expectedRejected: entries.filter((entry) => entry.oracle.verdict === 'rejected').length,
    adversarial: adversarialCounts,
    oracle: { path: `data/oracle/math-corpus-${profile}.json`, ...oracleStats },
    runtime: { path: `public/data/entries-${profile}.json`, ...runtimeStats },
    oracleSha256: sha256Json(entries.map((entry) => entry.id)),
  });
}

const manifest = {
  generatedAt: new Date().toISOString(),
  seed,
  format: 'math-workbook-entry-corpus/v1',
  profiles: manifestProfiles,
};
writeJson('artifacts/corpus-manifest.json', manifest);
writeJson('artifacts/generator-selfcheck.json', { generatedAt: manifest.generatedAt, seed, profiles: selfChecks });

console.log('[generate] 语料生成与内核自检通过');
for (const check of Object.values(selfChecks)) {
  console.log(
    `[generate] ${check.profile}: total=${check.total} accepted=${check.accepted} rejected=${check.rejected} legal=${check.legalCount} adversarial=${check.adversarialCount}`,
  );
}
