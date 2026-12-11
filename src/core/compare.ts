import type {
  AdjudicationResult,
  ReferenceComparison,
  ReferenceMismatch,
  StyleReferenceFile,
} from './types.js';

function stableJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map((item) => stableJson(item)).join(',')}]`;
  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record).sort().map((key) => `${JSON.stringify(key)}:${stableJson(record[key])}`).join(',')}}`;
  }
  return JSON.stringify(value);
}

export function compareWithReference(
  result: AdjudicationResult,
  reference: StyleReferenceFile,
): ReferenceComparison {
  const referenceById = new Map(reference.records.map((record) => [record.id, record]));
  const mismatches: ReferenceMismatch[] = [];
  const uncoveredIds: string[] = [];
  const missingReferenceIds: string[] = [];
  let normalizationMismatchCount = 0;
  const statusMismatches: ReferenceMismatch[] = [];
  const reasonMismatches: ReferenceMismatch[] = [];
  const traceMismatches: ReferenceMismatch[] = [];

  for (const decision of result.decisions) {
    const expected = referenceById.get(decision.id);
    if (!expected) {
      uncoveredIds.push(decision.id);
      continue;
    }

    if (decision.name !== expected.name) {
      normalizationMismatchCount += 1;
      mismatches.push({ id: decision.id, field: 'name', expected: expected.name, actual: decision.name });
    }
    if ((decision.normalizedValue ?? null) !== (expected.value ?? null)) {
      normalizationMismatchCount += 1;
      mismatches.push({ id: decision.id, field: 'value', expected: expected.value, actual: decision.normalizedValue });
    }

    if (decision.status !== expected.status) {
      const mismatch: ReferenceMismatch = { id: decision.id, field: 'status', expected: expected.status, actual: decision.status };
      mismatches.push(mismatch);
      statusMismatches.push(mismatch);
    }
    const actualReason = decision.reasonCode ?? null;
    const expectedReason = expected.reasonCode ?? null;
    if (actualReason !== expectedReason) {
      const mismatch: ReferenceMismatch = { id: decision.id, field: 'reasonCode', expected: expectedReason, actual: actualReason };
      mismatches.push(mismatch);
      reasonMismatches.push(mismatch);
    }

    if (expected.expansions) {
      const actualExpansions = decision.expansions.map((item) => ({ name: item.name, value: item.value }));
      if (stableJson(actualExpansions) !== stableJson(expected.expansions)) {
        mismatches.push({ id: decision.id, field: 'expansions', expected: expected.expansions, actual: actualExpansions });
      }
    }

    if (expected.traceVariables || expected.traceSourceIds) {
      const actualVariables = [...new Set(
        decision.trace
          .map((step) => step.name)
          .filter((name) => name.startsWith('--') || name === 'fallback'),
      )].sort();
      const actualSourceIds = [...new Set(
        decision.trace.map((step) => step.sourceDeclarationId).filter((id): id is string => Boolean(id)),
      )].sort();
      if (expected.traceVariables && stableJson(actualVariables) !== stableJson([...expected.traceVariables].sort())) {
        traceMismatches.push({ id: decision.id, field: 'trace', expected: expected.traceVariables, actual: actualVariables });
        mismatches.push({ id: decision.id, field: 'trace', expected: expected.traceVariables, actual: actualVariables });
      }
      if (expected.traceSourceIds && stableJson(actualSourceIds) !== stableJson([...expected.traceSourceIds].sort())) {
        traceMismatches.push({ id: decision.id, field: 'trace', expected: expected.traceSourceIds, actual: actualSourceIds });
        mismatches.push({ id: decision.id, field: 'trace', expected: expected.traceSourceIds, actual: actualSourceIds });
      }
    }

    if (expected.coveredBy !== undefined) {
      const actualWinner = decision.cascade.winnerId;
      if ((expected.coveredBy ?? null) !== (actualWinner ?? null)) {
        mismatches.push({ id: decision.id, field: 'coveredBy', expected: expected.coveredBy ?? null, actual: actualWinner });
      }
    }
  }

  const decisionIds = new Set(result.decisions.map((decision) => decision.id));
  for (const record of reference.records) {
    if (!decisionIds.has(record.id)) missingReferenceIds.push(record.id);
  }

  const pass = normalizationMismatchCount === 0
    && statusMismatches.length === 0
    && reasonMismatches.length === 0
    && traceMismatches.length === 0
    && missingReferenceIds.length === 0;

  return {
    schema: 'map-label-reference-comparison-v1',
    batchId: result.batchId,
    totalDeclarations: result.total,
    referenceRecords: reference.records.length,
    coveredCount: result.total - uncoveredIds.length,
    uncoveredIds,
    missingReferenceIds,
    mismatchCount: mismatches.length,
    mismatches: mismatches.slice(0, 200),
    normalizationMismatchCount,
    statusMismatches,
    reasonMismatches,
    traceMismatches,
    pass,
  };
}
