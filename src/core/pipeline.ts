import type {
  BatchResult,
  FragmentAnalysis,
  FragmentBatch,
  FragmentInput,
  FragmentReference,
} from './types.js';
import { parseHtmlFragment } from './html-parser.js';
import { buildReferenceFromModel, buildTableModel } from './table-model.js';
import { validateFragment } from './validator.js';
import { mergeLineages, summarizeDuplicateGroups } from './merge.js';

function emptyReference(fragment: FragmentInput): FragmentReference {
  return {
    fragmentId: fragment.id,
    lineageId: fragment.lineageId,
    ancestorBranch: fragment.ancestorBranch,
    form: fragment.form,
    expectedVerdict: 'accept',
    tablePath: 'table',
    rows: [],
    items: [],
    visibleTextUnion: [],
    linkTargets: [],
  };
}

export function analyzeFragment(input: FragmentInput): FragmentAnalysis {
    const byteLength = Buffer.byteLength(input.html, 'utf8');
    const parse = parseHtmlFragment(input.html);
    const model = buildTableModel(parse, input);
    const validation = validateFragment(input, parse);
    const issues = validation.issues;
    const verdict = issues.some((issue) => issue.severity === 'block') ? 'reject' : 'accept';
    const attribution: FragmentReference = model
      ? buildReferenceFromModel(input, model, verdict, validation.categories)
      : emptyReference(input);

    return {
      input,
      byteLength,
      issues,
      verdict,
      categories: validation.categories,
      attribution,
      canonicalHtml: model?.canonicalHtml ?? '',
      roleSummary: model
        ? model.items
            .filter((item) => item.kind === 'text')
            .slice(0, 24)
            .map((item) => ({ role: item.role, text: item.text, cellPath: item.cellPath }))
        : [],
    };
}

export function processBatch(batch: FragmentBatch): BatchResult {
  const analyses: FragmentAnalysis[] = batch.fragments.map((input) => analyzeFragment(input));
  return assembleBatchResult(batch, analyses);
}

export function assembleBatchResult(batch: FragmentBatch, analyses: FragmentAnalysis[]): BatchResult {
  const accepted = analyses.filter((analysis) => analysis.verdict === 'accept');
  const rejected = analyses.filter((analysis) => analysis.verdict === 'reject');
  const mergedLineages = mergeLineages(accepted);
  const duplicateGroups = summarizeDuplicateGroups(mergedLineages);
  const countsByCategory: Record<string, number> = {};
  for (const analysis of analyses) {
    for (const category of analysis.categories) {
      countsByCategory[category] = (countsByCategory[category] ?? 0) + 1;
    }
  }

  return {
    batchId: batch.batchId,
    seed: batch.seed,
    scale: batch.scale,
    total: analyses.length,
    acceptedCount: accepted.length,
    rejectedCount: rejected.length,
    analyses,
    accepted,
    rejected,
    mergedLineages,
    duplicateGroups,
    countsByCategory,
    processedAt: new Date().toISOString(),
  };
}

export function assertPartition(result: BatchResult): void {
  if (result.acceptedCount + result.rejectedCount !== result.total) {
    throw new Error(`Verdict partition mismatch: ${result.acceptedCount}+${result.rejectedCount} != ${result.total}`);
  }
  const ids = new Set<string>();
  for (const analysis of result.analyses) {
    if (ids.has(analysis.input.id)) throw new Error(`Duplicate fragment id in batch: ${analysis.input.id}`);
    ids.add(analysis.input.id);
    if (!analysis.issues.every((issue) => issue.range.byteStart >= 0 && issue.range.byteEnd <= analysis.byteLength)) {
      throw new Error(`Issue range outside fragment bytes for ${analysis.input.id}`);
    }
  }
}
