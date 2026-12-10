import { parseStrictFragment, createIssue } from './parser.js';
import type {
  AdmissionResult,
  BatchAdmissionReport,
  FragmentRecord,
  MaterializedFragment,
  IssueCategory,
  PlaceholderOccurrence,
} from './types.js';

const PLACEHOLDER_RE = /\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}/g;

function describePlaceholderSlot(template: string, start: number): Pick<PlaceholderOccurrence, 'slot' | 'attributeName' | 'quote'> {
  const before = template.slice(0, start);
  const lastLessThan = before.lastIndexOf('<');
  const lastGreaterThan = before.lastIndexOf('>');
  if (lastLessThan <= lastGreaterThan) return { slot: 'text' };

  let quote: string | undefined;
  for (let index = lastLessThan + 1; index < start; index += 1) {
    const char = template[index];
    if (quote) {
      if (char === quote) quote = undefined;
    } else if (char === '"' || char === "'") {
      quote = char;
    }
  }

  const prefix = template.slice(lastLessThan, start);
  const assignments = [...prefix.matchAll(/([A-Za-z_:][A-Za-z0-9_:.-]*)\s*=\s*(?:"|')?/g)];
  const attributeMatch = assignments[assignments.length - 1];
  if (quote || attributeMatch) {
    return { slot: 'attribute', attributeName: attributeMatch?.[1].toLowerCase(), quote };
  }
  return { slot: 'unknown' };
}

export function materializeFragment(record: Pick<FragmentRecord, 'id' | 'template' | 'values'>): MaterializedFragment {
  const { template, values, id } = record;
  const rawParts: string[] = [];
  const placeholders: PlaceholderOccurrence[] = [];
  let cursor = 0;
  let rawLength = 0;
  PLACEHOLDER_RE.lastIndex = 0;

  for (const match of template.matchAll(PLACEHOLDER_RE)) {
    const tokenStart = match.index ?? 0;
    const tokenEnd = tokenStart + match[0].length;
    const plain = template.slice(cursor, tokenStart);
    rawParts.push(plain);
    rawLength += plain.length;

    const key = match[1];
    const value = values[key] ?? '';
    const rawStart = rawLength;
    rawParts.push(value);
    rawLength += value.length;
    const rawEnd = rawLength;

    placeholders.push({
      key,
      templateStart: tokenStart,
      templateEnd: tokenEnd,
      rawStart,
      rawEnd,
      ...describePlaceholderSlot(template, tokenStart),
    });
    cursor = tokenEnd;
  }

  rawParts.push(template.slice(cursor));
  return { id, template, values, raw: rawParts.join(''), placeholders };
}

function auditPlaceholderSlots(materialized: MaterializedFragment): AdmissionResult['issues'] {
  const issues: AdmissionResult['issues'] = [];

  for (const occurrence of materialized.placeholders) {
    const value = materialized.values[occurrence.key] ?? '';
    if (!Object.prototype.hasOwnProperty.call(materialized.values, occurrence.key)) {
      issues.push(
        createIssue(
          'TEMPLATE_SLOT_ERROR',
          'text',
          materialized.raw,
          occurrence.rawStart,
          occurrence.rawEnd,
          `占位符 {{${occurrence.key}}} 没有对应替换数据，平台不得用空值静默掩盖字段缺失。`,
          '补齐该字段，或从模板中删除该占位符。',
        ),
      );
    }

    if (occurrence.slot === 'attribute' && occurrence.quote) {
      const breakoutIndex = value.indexOf(occurrence.quote);
      if (breakoutIndex >= 0) {
        const positionStart = occurrence.rawStart + breakoutIndex;
        issues.push(
          createIssue(
            'ATTRIBUTE_BREAKOUT',
            'attribute',
            materialized.raw,
            positionStart,
            positionStart + 1,
            `字段 ${occurrence.key} 位于 ${occurrence.attributeName ?? '属性'} 的 ${occurrence.quote} 引号上下文，替换值包含同类引号，会截断原属性并形成新的属性上下文。`,
            '目标名称等自由文本必须放在文本节点；若必须进入属性，应使用字段级白名单和属性编码，不得直接拼接。',
            value.slice(Math.max(0, breakoutIndex - 24), breakoutIndex + 80),
          ),
        );
      }
    }

    if (occurrence.slot === 'unknown') {
      issues.push(
        createIssue(
          'TEMPLATE_SLOT_ERROR',
          'attribute',
          materialized.raw,
          occurrence.rawStart,
          occurrence.rawEnd,
          `占位符 {{${occurrence.key}}} 出现在标签名或非属性值区域，模板槽位本身不在受控片段文法内。`,
          '把占位符移动到文本节点或已声明的引号属性值中。',
        ),
      );
    }
  }

  return issues;
}

export function adjudicateFragment(record: FragmentRecord): AdmissionResult {
  const startedAt = performance.now();
  const materialized = materializeFragment(record);
  const slotIssues = auditPlaceholderSlots(materialized);
  const parsed = parseStrictFragment(materialized.raw);
  const issues = [...slotIssues, ...parsed.issues];
  const decision = issues.length === 0 ? 'public' : 'return';

  return {
    id: record.id,
    decision,
    issues,
    raw: materialized.raw,
    safeTree: decision === 'public' ? parsed.tree : undefined,
    visibleText: parsed.visibleText,
    boundarySignature: parsed.boundarySignature,
    durationMs: performance.now() - startedAt,
    placeholderCount: materialized.placeholders.length,
  };
}

export function adjudicateBatch(records: readonly FragmentRecord[], profile: BatchAdmissionReport['profile'] = 'custom'): BatchAdmissionReport {
  const startedAt = performance.now();
  const results = records.map((record) => adjudicateFragment(record));
  const categoryCounts: Record<IssueCategory, number> = { attribute: 0, element: 0, text: 0 };

  for (const result of results) {
    for (const issue of result.issues) categoryCounts[issue.category] += 1;
  }

  const legalRecords = records.filter((record) => record.kind === 'legal-reference');
  const suspiciousRecords = records.filter((record) => record.kind === 'suspicious');
  const legalById = new Map(legalRecords.map((record) => [record.id, record]));
  const suspiciousById = new Map(suspiciousRecords.map((record) => [record.id, record]));

  const legalResults = results.filter((result) => legalById.has(result.id));
  const suspiciousResults = results.filter((result) => suspiciousById.has(result.id));

  return {
    profile,
    total: records.length,
    publicCount: results.filter((result) => result.decision === 'public').length,
    returnCount: results.filter((result) => result.decision === 'return').length,
    legalTotal: legalRecords.length,
    legalPublic: legalResults.filter((result) => result.decision === 'public').length,
    legalRejected: legalResults.filter((result) => result.decision === 'return').length,
    suspiciousTotal: suspiciousRecords.length,
    suspiciousReleased: suspiciousResults.filter((result) => result.decision === 'public').length,
    categoryCounts,
    results,
    durationMs: performance.now() - startedAt,
  };
}

export function percentile(samples: readonly number[], ratio: number): number {
  if (samples.length === 0) return 0;
  const sorted = [...samples].sort((left, right) => left - right);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * ratio) - 1));
  return sorted[index] ?? 0;
}

export function measurePerFragmentLatency(records: readonly FragmentRecord[], rounds = 9): {
  p50Ms: number;
  p95Ms: number;
  maxMs: number;
  medianByFragmentP95: number;
} {
  const perFragmentMedians: number[] = [];
  const allSamples: number[] = [];
  for (const record of records) {
    const samples: number[] = [];
    for (let round = 0; round < rounds; round += 1) {
      samples.push(adjudicateFragment(record).durationMs);
    }
    samples.sort((left, right) => left - right);
    const median = samples[Math.floor(samples.length / 2)] ?? 0;
    perFragmentMedians.push(median);
    allSamples.push(...samples);
  }
  return {
    p50Ms: percentile(allSamples, 0.5),
    p95Ms: percentile(allSamples, 0.95),
    maxMs: Math.max(...allSamples),
    medianByFragmentP95: percentile(perFragmentMedians, 0.95),
  };
}
