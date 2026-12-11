import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { adjudicateFragment } from '../src/core/adjudicate.js';
import { percentile, stableFingerprint } from '../src/core/location.js';
import type {
  CorpusFile,
  IssueCategory,
  OracleEntry,
  OracleFile,
  Placement,
  Scale,
  Verdict,
} from '../src/core/types.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const artifacts = resolve(root, 'artifacts');
mkdirSync(artifacts, { recursive: true });
const PLACEMENTS: Placement[] = ['editor', 'entry', 'embed'];
const CATEGORIES: IssueCategory[] = ['link-protocol', 'attribute-boundary', 'inline-vector', 'text-attribution'];

function readJson<T>(path: string): T {
  return JSON.parse(readFileSync(resolve(root, path), 'utf8')) as T;
}

function shuffle<T>(values: T[], seed: number): T[] {
  let state = seed >>> 0;
  const random = (): number => {
    state += 0x6d2b79f5;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
  const result = [...values];
  for (let index = result.length - 1; index > 0; index -= 1) {
    const swap = Math.floor(random() * (index + 1));
    [result[index], result[swap]] = [result[swap], result[index]];
  }
  return result;
}

function sameArray(left: string[], right: string[]): boolean {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}

interface ProfileAudit {
  profile: Scale;
  total: number;
  counts: Record<Verdict, number>;
  categoryCounts: Record<IssueCategory, number>;
  returned: number;
  releasePlusReturned: number;
  legalFalseRejects: number;
  adversarialMisses: number;
  untraceableIssues: number;
  verdictMismatches: number;
  placementMismatches: number;
  textMismatches: number;
  altMismatches: number;
  linkMismatches: number;
  applicableMismatches: number;
  orderFlips: number;
  depthFlips: number;
  p95Ms: number;
  maxMs: number;
  fingerprint: string;
}

function auditProfile(profile: Scale): ProfileAudit {
  const corpus = readJson<CorpusFile>(`public/data/fragments-${profile}.json`);
  const oracle = readJson<OracleFile>(`data/oracle/fragments-${profile}.oracle.json`);
  const oracleById = new Map<string, OracleEntry>(oracle.entries.map((entry) => [entry.id, entry]));
  const counts: Record<Verdict, number> = { release: 0, rewrite: 0, reject: 0 };
  const categoryCounts: Record<IssueCategory, number> = {
    'link-protocol': 0,
    'attribute-boundary': 0,
    'inline-vector': 0,
    'text-attribution': 0,
  };
  let legalFalseRejects = 0;
  let adversarialMisses = 0;
  let untraceableIssues = 0;
  let verdictMismatches = 0;
  let placementMismatches = 0;
  let textMismatches = 0;
  let altMismatches = 0;
  let linkMismatches = 0;
  let applicableMismatches = 0;
  const durations: number[] = [];
  const results = new Map<string, ReturnType<typeof adjudicateFragment>>();

  for (const fragment of corpus.fragments) {
    const entry = oracleById.get(fragment.id);
    if (!entry) throw new Error(`oracle 缺少 ${fragment.id}`);
    const started = performance.now();
    const actual = adjudicateFragment(fragment);
    durations.push(performance.now() - started);
    results.set(fragment.id, actual);
    counts[actual.verdict] += 1;
    for (const issue of actual.issues) {
      categoryCounts[issue.category] += 1;
      if (
        issue.location.offsetStart < 0
        || issue.location.offsetEnd > fragment.text.length
        || issue.location.offsetEnd <= issue.location.offsetStart
        || issue.location.line < 1
        || issue.location.column < 1
      ) {
        untraceableIssues += 1;
      }
    }
    if (actual.verdict !== entry.expected.verdict) {
      verdictMismatches += 1;
      if (entry.expected.verdict === 'release') legalFalseRejects += 1;
      if (entry.expected.verdict !== 'release' && actual.verdict === 'release') adversarialMisses += 1;
    }
    for (const placement of PLACEMENTS) {
      const expected = entry.expected[placement];
      const observed = actual.placements[placement];
      if (observed.applicable !== expected.applicable) applicableMismatches += 1;
      if (observed.visibleText !== expected.visibleText) textMismatches += 1;
      if (!sameArray(observed.imageAlts, expected.imageAlts)) altMismatches += 1;
      if (!sameArray(observed.linkTargets, expected.linkTargets)) linkMismatches += 1;
      if (
        observed.applicable !== expected.applicable
        || observed.visibleText !== expected.visibleText
        || !sameArray(observed.imageAlts, expected.imageAlts)
        || !sameArray(observed.linkTargets, expected.linkTargets)
      ) {
        placementMismatches += 1;
      }
    }
    if (actual.verdict !== 'release' && actual.issues.length === 0) untraceableIssues += 1;
  }

  const ordered = shuffle(corpus.fragments, 20261211 + corpus.fragments.length);
  let orderFlips = 0;
  for (const fragment of ordered) {
    const baseline = results.get(fragment.id);
    const actual = adjudicateFragment(fragment);
    if (!baseline || actual.verdict !== baseline.verdict || actual.fingerprint !== baseline.fingerprint) {
      orderFlips += 1;
      continue;
    }
    for (const placement of PLACEMENTS) {
      if (
        actual.placements[placement].visibleText !== baseline.placements[placement].visibleText
        || !sameArray(actual.placements[placement].imageAlts, baseline.placements[placement].imageAlts)
        || !sameArray(actual.placements[placement].linkTargets, baseline.placements[placement].linkTargets)
      ) {
        orderFlips += 1;
        break;
      }
    }
  }

  let depthFlips = 0;
  for (const fragment of corpus.fragments) {
    const baseline = results.get(fragment.id);
    const tight = adjudicateFragment(fragment, { editorMaxDepth: 3, entryMaxDepth: 3, embedMaxDepth: 3 });
    if (!baseline || tight.verdict !== baseline.verdict) {
      depthFlips += 1;
      continue;
    }
    for (const placement of PLACEMENTS) {
      if (
        tight.placements[placement].visibleText !== baseline.placements[placement].visibleText
        || !sameArray(tight.placements[placement].imageAlts, baseline.placements[placement].imageAlts)
        || !sameArray(tight.placements[placement].linkTargets, baseline.placements[placement].linkTargets)
      ) {
        depthFlips += 1;
        break;
      }
    }
  }

  const returned = counts.rewrite + counts.reject;
  const p95Ms = Number(percentile(durations, 0.95).toFixed(4));
  const maxMs = Number(Math.max(0, ...durations).toFixed(4));
  const batchFingerprint = stableFingerprint(
    [...results].sort(([left], [right]) => left.localeCompare(right)).map(([id, result]) => `${id}:${result.fingerprint}`).join('|'),
  );
  const summary: ProfileAudit = {
    profile,
    total: corpus.fragments.length,
    counts,
    categoryCounts,
    returned,
    releasePlusReturned: counts.release + returned,
    legalFalseRejects,
    adversarialMisses,
    untraceableIssues,
    verdictMismatches,
    placementMismatches,
    textMismatches,
    altMismatches,
    linkMismatches,
    applicableMismatches,
    orderFlips,
    depthFlips,
    p95Ms,
    maxMs,
    fingerprint: batchFingerprint,
  };

  const ledger = corpus.fragments.map((fragment) => {
    const actual = results.get(fragment.id)!;
    return {
      id: fragment.id,
      kind: fragment.kind,
      title: fragment.title,
      verdict: actual.verdict,
      categories: [...new Set(actual.issues.map((issue) => issue.category))],
      issueCodes: actual.issues.map((issue) => issue.code),
      locations: actual.issues.map((issue) => issue.location),
      maxDepth: actual.maxDepth,
      placements: Object.fromEntries(PLACEMENTS.map((placement) => [
        placement,
        {
          applicable: actual.placements[placement].applicable,
          flattened: actual.placements[placement].flattened,
          visibleText: actual.placements[placement].visibleText,
          imageAlts: actual.placements[placement].imageAlts,
          linkTargets: actual.placements[placement].linkTargets,
        },
      ])),
      fingerprint: actual.fingerprint,
    };
  });
  writeFileSync(resolve(artifacts, `fragment-ledger-${profile}.json`), `${JSON.stringify({ profile, total: ledger.length, entries: ledger }, null, 2)}\n`, 'utf8');
  const adjudicationEntries = corpus.fragments.map((fragment) => {
    const actual = results.get(fragment.id)!;
    return {
      id: actual.id,
      verdict: actual.verdict,
      issues: actual.issues,
      canonical: actual.canonical,
      placements: actual.placements,
      maxDepth: actual.maxDepth,
      fingerprint: actual.fingerprint,
    };
  });
  writeFileSync(
    resolve(artifacts, `adjudication-${profile}.json`),
    `${JSON.stringify({ profile, total: adjudicationEntries.length, entries: adjudicationEntries }, null, 2)}\n`,
    'utf8',
  );

  const missingCategories = CATEGORIES.filter((category) => categoryCounts[category] === 0);
  if (missingCategories.length > 0) throw new Error(`${profile} 缺少问题类别：${missingCategories.join(',')}`);
  if (legalFalseRejects > 2) throw new Error(`${profile} 合法误退 ${legalFalseRejects} > 2`);
  if (adversarialMisses > 0) throw new Error(`${profile} 不可发布片段放行 ${adversarialMisses}`);
  if (verdictMismatches > 0 || placementMismatches > 0) throw new Error(`${profile} 裁定/归属不一致：${verdictMismatches}/${placementMismatches}`);
  if (untraceableIssues > 0) throw new Error(`${profile} 不可定位问题 ${untraceableIssues}`);
  if (orderFlips > 0) throw new Error(`${profile} 乱序翻转 ${orderFlips}`);
  if (depthFlips > 0) throw new Error(`${profile} 深度收紧翻转 ${depthFlips}`);

  console.log(`[audit] ${profile}: total=${summary.total} verdicts=${JSON.stringify(counts)} returned=${returned} legalFalseRejects=${legalFalseRejects} mismatches=${verdictMismatches}/${placementMismatches} orderFlips=${orderFlips} depthFlips=${depthFlips} p95=${p95Ms}ms`);
  return summary;
}

const base = auditProfile('base');
const triple = auditProfile('triple');
const report = {
  generatedAt: new Date().toISOString(),
  checks: {
    zeroVerdictMismatch: base.verdictMismatches === 0 && triple.verdictMismatches === 0,
    zeroPlacementMismatch: base.placementMismatches === 0 && triple.placementMismatches === 0,
    zeroTextMismatch: base.textMismatches === 0 && triple.textMismatches === 0,
    zeroAltMismatch: base.altMismatches === 0 && triple.altMismatches === 0,
    zeroLinkMismatch: base.linkMismatches === 0 && triple.linkMismatches === 0,
    zeroApplicableMismatch: base.applicableMismatches === 0 && triple.applicableMismatches === 0,
    zeroUntraceable: base.untraceableIssues === 0 && triple.untraceableIssues === 0,
    zeroOrderFlips: base.orderFlips === 0 && triple.orderFlips === 0,
    zeroDepthFlips: base.depthFlips === 0 && triple.depthFlips === 0,
    legalFalseRejectsWithinTwo: base.legalFalseRejects <= 2 && triple.legalFalseRejects <= 2,
    adversarialCovered: base.adversarialMisses === 0 && triple.adversarialMisses === 0,
    countsConserved: base.releasePlusReturned === base.total && triple.releasePlusReturned === triple.total,
    tripleIsThreeTimes: triple.total === base.total * 3,
  },
  profiles: { base, triple },
};
writeFileSync(resolve(artifacts, 'audit-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
const failed = Object.entries(report.checks).filter(([, value]) => !value);
if (failed.length > 0) {
  throw new Error(`审计失败：${failed.map(([key]) => key).join(',')}`);
}
console.log('[audit] pass');
