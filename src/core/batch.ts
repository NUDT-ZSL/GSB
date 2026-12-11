import { stableHash } from './entities.js';
import { adjudicateFragment, DEFAULT_ORIGIN } from './adjudicate.js';
import type {
  BatchResult,
  BatchSummary,
  FragmentInput,
  FragmentResult,
  IssueCategory,
} from './types.js';

function percentile(sortedAsc: number[], ratio: number): number {
  if (sortedAsc.length === 0) return 0;
  const index = Math.min(sortedAsc.length - 1, Math.ceil(sortedAsc.length * ratio) - 1);
  return sortedAsc[index] ?? 0;
}

function summaryFor(results: FragmentResult[]): BatchSummary {
  const categoryCounts: Record<IssueCategory, number> = {
    'hidden-focus-order': 0,
    'external-reference': 0,
    'embedded-vector': 0,
    'entity-stack': 0,
  };
  let release = 0;
  let rewrite = 0;
  let reject = 0;
  let legalRejected = 0;
  for (const result of results) {
    if (result.decision === 'release') release += 1;
    if (result.decision === 'rewrite') rewrite += 1;
    if (result.decision === 'reject') reject += 1;
    if (result.legal && result.decision === 'reject') legalRejected += 1;
    if (result.category) categoryCounts[result.category] += 1;
  }
  return {
    total: results.length,
    release,
    rewrite,
    reject,
    legal: results.filter((result) => result.legal).length,
    legalRejected,
    categoryCounts,
    distinctIds: new Set(results.map((result) => result.id)).size,
    duplicateOccurrences: results.filter((result) => result.duplicateOf !== null).length,
  };
}

export function adjudicateBatch(
  fragments: FragmentInput[],
  options: { profile?: string; origin?: string; now?: () => number } = {},
): BatchResult {
  const origin = options.origin ?? DEFAULT_ORIGIN;
  const now = options.now ?? (() => (typeof performance !== 'undefined' ? performance.now() : Date.now()));
  const canonicalById = new Map<string, FragmentResult>();
  const results = fragments.map((fragment, occurrence) => {
    const cached = canonicalById.get(fragment.id);
    if (cached) {
      return {
        ...cached,
        occurrence: fragment.occurrence ?? occurrence,
        duplicateOf: cached.id,
        legal: fragment.legal ?? cached.legal,
        elapsedMs: 0,
      };
    }
    const result = adjudicateFragment(
      { ...fragment, occurrence: fragment.occurrence ?? occurrence },
      origin,
      now,
    );
    canonicalById.set(result.id, result);
    return result;
  });
  const byId = new Map<string, FragmentResult>();
  const byFixtureId = new Map<string, FragmentResult>();
  for (const result of results) {
    if (!byId.has(result.id)) byId.set(result.id, result);
    if (!byFixtureId.has(result.fixtureId)) byFixtureId.set(result.fixtureId, result);
  }
  const samples = results.map((result) => result.elapsedMs).sort((left, right) => left - right);
  const signature = stableHash(
    results
      .map((result) =>
        [
          result.id,
          result.fixtureId,
          result.decision,
          result.category ?? '',
          result.focusOrder.join(','),
          result.hitTargets.join(','),
          result.tooltips.join(','),
        ].join('|'),
      )
      .join('\n'),
  );
  return {
    profile: options.profile ?? 'custom',
    results,
    byId,
    byFixtureId,
    summary: summaryFor(results),
    p50Ms: percentile(samples, 0.5),
    p95Ms: percentile(samples, 0.95),
    maxMs: samples[samples.length - 1] ?? 0,
    signature,
  };
}

export function formatDecisionCounts(summary: BatchSummary): string {
  return `放行 ${summary.release} / 改写 ${summary.rewrite} / 退回 ${summary.reject} = ${summary.total}`;
}
