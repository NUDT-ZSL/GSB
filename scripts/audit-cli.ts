import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildCorpus } from './corpus-content.js';
import { adjudicateFragment } from '../src/core/security.js';
import { percentile, stableFingerprint } from '../src/core/location.js';
import type { BatchAdjudicationReport, IssueCategory, OracleFile, Scale, Verdict } from '../src/core/types.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
mkdirSync(resolve(root, 'artifacts'), { recursive: true });

function buildReport(profile: Scale): BatchAdjudicationReport {
  const corpus = buildCorpus(profile);
  const counts: Record<Verdict, number> = { public: 0, rewrite: 0, reject: 0 };
  const categoryCounts: Record<IssueCategory, number> = {
    'math-nested-markup': 0,
    'foreign-namespace-element': 0,
    'event-attribute': 0,
    'link-writing': 0,
  };
  const durations: number[] = [];
  const entries: BatchAdjudicationReport['entries'] = [];
  let ownershipMismatches = 0;
  let verdictMismatches = 0;
  let untraceableIssues = 0;
  let formulaDenominator = 0;
  let formulaMatched = 0;
  const fingerprints: string[] = [];

  for (const fragment of corpus.fragments) {
    const seed = corpus.seedByFragmentId.get(fragment.id)!;
    const started = performance.now();
    const result = adjudicateFragment(fragment);
    durations.push(performance.now() - started);
    counts[result.verdict] += 1;
    fingerprints.push(result.fingerprint);
    if (result.verdict !== seed.verdict) verdictMismatches += 1;
    if (seed.fidelity) {
      formulaDenominator += 1;
      if (result.document.mathRoots.length > 0) formulaMatched += 1;
    }
    for (const issue of result.issues) {
      categoryCounts[issue.category] += 1;
      const location = issue.location;
      if (!issue.code || !issue.category || !issue.message || !issue.suggestion ||
        location.line < 1 || location.column < 1 || location.offsetEnd <= location.offsetStart ||
        location.offsetEnd > fragment.text.length || !location.token) {
        untraceableIssues += 1;
      }
    }
    entries.push({
      id: fragment.id,
      verdict: result.verdict,
      issueCount: result.issues.length,
      categories: [...new Set(result.issues.map((issue) => issue.category))],
      fingerprint: result.fingerprint,
    });
  }

  let orderFlips = 0;
  let carrierFlips = 0;
  for (const fragment of corpus.fragments) {
    const canonical = adjudicateFragment(fragment);
    const reversedResult = adjudicateFragment({ ...fragment, ordinal: fragment.ordinal * -1 });
    if (reversedResult.verdict !== canonical.verdict || reversedResult.fingerprint !== canonical.fingerprint) orderFlips += 1;
    for (const carrier of ['body', 'formula', 'figure', 'legend', 'inline'] as const) {
      const moved = adjudicateFragment({ ...fragment, carrier });
      if (moved.verdict !== canonical.verdict || moved.fingerprint !== canonical.fingerprint) carrierFlips += 1;
    }
  }

  const sorted = [...durations].sort((left, right) => left - right);
  return {
    profile,
    total: corpus.fragments.length,
    counts,
    categoryCounts,
    issueCount: entries.reduce((sum, entry) => sum + entry.issueCount, 0),
    ownershipMismatches,
    verdictMismatches,
    untraceableIssues,
    orderFlips,
    carrierFlips,
    formulaFidelity: {
      denominator: formulaDenominator,
      matched: formulaMatched,
      ratio: formulaDenominator ? Number((formulaMatched / formulaDenominator).toFixed(6)) : 1,
    },
    p95Ms: Number(percentile(sorted, 0.95).toFixed(4)),
    maxMs: Number((sorted.at(-1) ?? 0).toFixed(4)),
    fingerprint: stableFingerprint(fingerprints.join('|')),
    entries,
  };
}

const oraclePath = process.argv[2];
const reportPath = process.argv[3];
if (oraclePath && reportPath) {
  const oracle = JSON.parse(readFileSync(resolve(root, oraclePath), 'utf8')) as OracleFile;
  const corpus = buildCorpus(oracle.profile);
  let mismatches = 0;
  for (const entry of oracle.entries) {
    const fragment = corpus.fragments.find((item) => item.id === entry.id);
    if (!fragment) {
      mismatches += 1;
      continue;
    }
    const result = adjudicateFragment(fragment);
    if (result.verdict !== entry.result.verdict || JSON.stringify(result.document.root) !== JSON.stringify(entry.result.document.root)) {
      mismatches += 1;
    }
  }
  const report = { oracle: oraclePath, total: oracle.entries.length, mismatches };
  writeFileSync(resolve(root, reportPath), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
  console.log(`[audit] oracle=${oraclePath} total=${oracle.entries.length} mismatches=${mismatches}`);
  if (mismatches > 0) process.exitCode = 1;
} else {
  const base = buildReport('base');
  const triple = buildReport('triple');
  const report = { generatedAt: new Date().toISOString(), base, triple };
  writeFileSync(resolve(root, 'artifacts/adjudication-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
  writeFileSync(resolve(root, 'artifacts/adjudication-base.json'), `${JSON.stringify(base, null, 2)}\n`, 'utf8');
  writeFileSync(resolve(root, 'artifacts/adjudication-triple.json'), `${JSON.stringify(triple, null, 2)}\n`, 'utf8');
  console.log(`[audit] base total=${base.total} verdicts=${JSON.stringify(base.counts)} traceable=${base.untraceableIssues === 0} flips=${base.orderFlips}/${base.carrierFlips}`);
  console.log(`[audit] triple total=${triple.total} verdicts=${JSON.stringify(triple.counts)} traceable=${triple.untraceableIssues === 0} flips=${triple.orderFlips}/${triple.carrierFlips}`);
}
