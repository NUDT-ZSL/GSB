import type { BatchResult, FragmentReference, ReferenceFile } from './types.js';

export interface AttributionMismatch {
  fragmentId: string;
  kind: 'row' | 'cell' | 'text' | 'link' | 'count' | 'verdict';
  path?: string;
  expected?: unknown;
  actual?: unknown;
  message: string;
}

function comparableItem(item: FragmentReference['items'][number]) {
  return {
    text: item.text,
    href: item.href ?? '',
    rowIndex: item.rowIndex,
    rowSegment: item.rowSegment,
    cellOrdinal: item.cellOrdinal,
    cellPath: item.cellPath,
    gridRow: item.gridRow,
    gridCol: item.gridCol,
    rowspan: item.rowspan,
    colspan: item.colspan,
    role: item.role,
  };
}

export function compareFragmentReference(actual: FragmentReference, expected: FragmentReference): AttributionMismatch[] {
  const mismatches: AttributionMismatch[] = [];
  if (actual.fragmentId !== expected.fragmentId) {
    mismatches.push({ fragmentId: expected.fragmentId, kind: 'count', message: `fragment id ${actual.fragmentId} !== ${expected.fragmentId}` });
  }
  if (actual.rows.length !== expected.rows.length) {
    mismatches.push({
      fragmentId: expected.fragmentId,
      kind: 'row',
      message: `row count ${actual.rows.length} !== reference ${expected.rows.length}`,
      expected: expected.rows.length,
      actual: actual.rows.length,
    });
  }

  const rowCount = Math.min(actual.rows.length, expected.rows.length);
  for (let rowIndex = 0; rowIndex < rowCount; rowIndex += 1) {
    const actualRow = actual.rows[rowIndex];
    const expectedRow = expected.rows[rowIndex];
    for (const field of ['section', 'rowIndex', 'rowSegment', 'rowLabel', 'domPath'] as const) {
      if (actualRow[field] !== expectedRow[field]) {
        mismatches.push({
          fragmentId: expected.fragmentId,
          kind: 'row',
          path: `${expectedRow.rowSegment}.${field}`,
          message: `row field ${field} mismatch`,
          expected: expectedRow[field] ?? null,
          actual: actualRow[field] ?? null,
        });
      }
    }
    const cellCount = Math.min(actualRow.cells.length, expectedRow.cells.length);
    if (actualRow.cells.length !== expectedRow.cells.length) {
      mismatches.push({
        fragmentId: expected.fragmentId,
        kind: 'cell',
        path: expectedRow.rowSegment,
        message: `cell count ${actualRow.cells.length} !== ${expectedRow.cells.length}`,
        expected: expectedRow.cells.length,
        actual: actualRow.cells.length,
      });
    }
    for (let cellIndex = 0; cellIndex < cellCount; cellIndex += 1) {
      const actualCell = actualRow.cells[cellIndex];
      const expectedCell = expectedRow.cells[cellIndex];
      for (const field of ['cellOrdinal', 'tag', 'cellPath', 'gridRow', 'gridCol', 'rowspan', 'colspan', 'role'] as const) {
        if (actualCell[field] !== expectedCell[field]) {
          mismatches.push({
            fragmentId: expected.fragmentId,
            kind: 'cell',
            path: expectedCell.cellPath,
            message: `cell field ${field} mismatch`,
            expected: expectedCell[field],
            actual: actualCell[field],
          });
        }
      }
    }
  }

  const actualTexts = actual.items.filter((item) => item.kind === 'text').map(comparableItem);
  const expectedTexts = expected.items.filter((item) => item.kind === 'text').map(comparableItem);
  if (actualTexts.length !== expectedTexts.length) {
    mismatches.push({
      fragmentId: expected.fragmentId,
      kind: 'text',
      message: `text item count ${actualTexts.length} !== reference ${expectedTexts.length}`,
      expected: expectedTexts.length,
      actual: actualTexts.length,
    });
  }
  const textCount = Math.min(actualTexts.length, expectedTexts.length);
  for (let index = 0; index < textCount; index += 1) {
    const actualText = actualTexts[index];
    const expectedText = expectedTexts[index];
    for (const key of Object.keys(expectedText) as Array<keyof typeof expectedText>) {
      if (actualText[key] !== expectedText[key]) {
        mismatches.push({
          fragmentId: expected.fragmentId,
          kind: 'text',
          path: expectedText.cellPath,
          message: `text[${index}] field ${key} mismatch: ${String(expectedText.text).slice(0, 40)}`,
          expected: expectedText[key],
          actual: actualText[key],
        });
      }
    }
  }

  const actualLinks = actual.items.filter((item) => item.kind === 'link').map(comparableItem);
  const expectedLinks = expected.items.filter((item) => item.kind === 'link').map(comparableItem);
  if (actualLinks.length !== expectedLinks.length) {
    mismatches.push({
      fragmentId: expected.fragmentId,
      kind: 'link',
      message: `link item count ${actualLinks.length} !== reference ${expectedLinks.length}`,
      expected: expectedLinks.length,
      actual: actualLinks.length,
    });
  }
  const linkCount = Math.min(actualLinks.length, expectedLinks.length);
  for (let index = 0; index < linkCount; index += 1) {
    const actualLink = actualLinks[index];
    const expectedLink = expectedLinks[index];
    for (const key of Object.keys(expectedLink) as Array<keyof typeof expectedLink>) {
      if (actualLink[key] !== expectedLink[key]) {
        mismatches.push({
          fragmentId: expected.fragmentId,
          kind: 'link',
          path: expectedLink.cellPath,
          message: `link[${index}] field ${key} mismatch: ${expectedLink.href}`,
          expected: expectedLink[key],
          actual: actualLink[key],
        });
      }
    }
  }

  return mismatches;
}

export interface CoreComparisonReport {
  checkedLegalFragments: number;
  comparedFragments: number;
  mismatchCount: number;
  mismatches: AttributionMismatch[];
  falseRejects: Array<{ fragmentId: string; categories: string[]; issues: string[] }>;
  missedMutations: string[];
  verdictCounts: { accept: number; reject: number };
}

export function compareBatchToReference(result: BatchResult, reference: ReferenceFile, manifest?: {
  fragments: Array<{ id: string; expectedVerdict: 'accept' | 'reject'; categories: string[] }>;
}): CoreComparisonReport {
  const referenceById = new Map(reference.fragments.map((fragment) => [fragment.fragmentId, fragment]));
  const manifestById = new Map((manifest?.fragments ?? []).map((fragment) => [fragment.id, fragment]));
  const mismatches: AttributionMismatch[] = [];
  const falseRejects: CoreComparisonReport['falseRejects'] = [];
  const missedMutations: string[] = [];
  let checkedLegalFragments = 0;
  let comparedFragments = 0;

  for (const analysis of result.analyses) {
    const expectedReference = referenceById.get(analysis.input.id);
    const manifestEntry = manifestById.get(analysis.input.id);
    const expectedVerdict = manifestEntry?.expectedVerdict ?? expectedReference?.expectedVerdict ?? 'accept';

    if (expectedVerdict === 'accept') {
      checkedLegalFragments += 1;
      if (analysis.verdict === 'reject') {
        falseRejects.push({
          fragmentId: analysis.input.id,
          categories: analysis.categories,
          issues: analysis.issues.map((issue) => `${issue.code}:${issue.path}:${issue.message}`),
        });
      }
      if (expectedReference) {
        comparedFragments += 1;
        mismatches.push(...compareFragmentReference(analysis.attribution, expectedReference));
      }
    } else if (analysis.verdict === 'accept') {
      missedMutations.push(analysis.input.id);
    }
  }

  return {
    checkedLegalFragments,
    comparedFragments,
    mismatchCount: mismatches.length,
    mismatches: mismatches.slice(0, 200),
    falseRejects,
    missedMutations,
    verdictCounts: { accept: result.acceptedCount, reject: result.rejectedCount },
  };
}
