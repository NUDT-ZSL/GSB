import type { BatchFailureDigest, FailureSummaryEntry, ReviewIssue } from './types.js';

export const FAILURE_SUMMARY_LIMIT_BYTES = 256 * 1024;

export function issueToFailureEntry(fragmentId: string, lineageId: string | undefined, issue: ReviewIssue): FailureSummaryEntry {
  return {
    fragmentId,
    lineageId,
    byteStart: issue.range.byteStart,
    byteEnd: issue.range.byteEnd,
    category: issue.category,
    path: issue.path.slice(0, 220),
    reason: issue.message.slice(0, 320),
  };
}

function compactEntry(entry: FailureSummaryEntry): FailureSummaryEntry {
  return {
    ...entry,
    path: entry.path.slice(0, 160),
    reason: entry.reason.slice(0, 240),
  };
}

export function serializeFailureDigest(digest: BatchFailureDigest): string {
  return JSON.stringify(digest, null, 2);
}

export function buildFailureDigest(
  entries: FailureSummaryEntry[],
  batchId?: string,
  limitBytes: number = FAILURE_SUMMARY_LIMIT_BYTES,
): BatchFailureDigest {
  const compact = entries.map(compactEntry);
  let selected = compact;

  while (selected.length > 0) {
    const candidate: BatchFailureDigest = {
      status: 'failed',
      batchId,
      totalEntries: entries.length,
      truncated: selected.length < entries.length,
      summaryBytes: Buffer.byteLength(JSON.stringify({
        status: 'failed',
        batchId,
        totalEntries: entries.length,
        truncated: selected.length < entries.length,
        entries: selected,
      }, null, 2), 'utf8'),
      entries: selected,
    };
    if (candidate.summaryBytes <= limitBytes) {
      return candidate;
    }
    selected = selected.slice(0, -1);
  }

  const empty: BatchFailureDigest = {
    status: 'failed',
    batchId,
    totalEntries: entries.length,
    truncated: true,
    summaryBytes: Buffer.byteLength(JSON.stringify({ status: 'failed', batchId, totalEntries: entries.length, truncated: true, entries: [] }), 'utf8'),
    entries: [],
  };
  return empty;
}
