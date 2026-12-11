import type {
  AttributionEntry,
  ReferenceManifest,
  StyleSourceKind,
  TrackedProp,
  ViewId,
} from './types';

export interface MismatchDetail {
  elementId: string;
  view: ViewId;
  prop: TrackedProp;
  expected: { value: string; source: StyleSourceKind };
  actual: { value: string; source: StyleSourceKind };
}

export interface VerifyResult {
  mismatchedElements: number;
  details: MismatchDetail[];
  checkedExpectations: number;
}

/** 与逐元素独立核定清单逐条比对取值与来源（要求 1）。 */
export function verifyAgainstReference(
  byView: Record<ViewId, Map<string, AttributionEntry[]>>,
  manifest: ReferenceManifest,
): VerifyResult {
  const details: MismatchDetail[] = [];
  let checkedExpectations = 0;

  for (const expectation of manifest.expectations) {
    const actualEntries = byView[expectation.view]?.get(expectation.elementId);
    if (actualEntries === undefined) {
      continue;
    }
    for (const [prop, expected] of Object.entries(expectation.props) as Array<
      [TrackedProp, { value: string; source: StyleSourceKind }]
    >) {
      checkedExpectations += 1;
      const actual = actualEntries.find((entry) => entry.prop === prop);
      if (
        actual === undefined ||
        actual.effectiveValue !== expected.value ||
        actual.winningSource !== expected.source
      ) {
        details.push({
          elementId: expectation.elementId,
          view: expectation.view,
          prop,
          expected,
          actual:
            actual === undefined
              ? { value: '<missing>', source: 'editor-base' }
              : { value: actual.effectiveValue, source: actual.winningSource },
        });
      }
    }
  }

  const mismatchedElements = new Set(details.map((detail) => detail.elementId)).size;
  return { mismatchedElements, details, checkedExpectations };
}

export interface FlipDetail {
  elementId: string;
  prop: TrackedProp;
  catalog: { value: string; source: StyleSourceKind };
  article: { value: string; source: StyleSourceKind };
  formula: { value: string; source: StyleSourceKind };
}

/** 同一元素跨三处视图的来源/取值翻转检测（要求 2）。 */
export function detectCrossViewFlips(
  byView: Record<ViewId, Map<string, AttributionEntry[]>>,
): { flipElements: number; details: FlipDetail[] } {
  const details: FlipDetail[] = [];
  const elementIds = [...byView['catalog']!.keys()];

  for (const elementId of elementIds) {
    const catalog = byView['catalog']!.get(elementId)!;
    const article = byView['article']!.get(elementId)!;
    const formula = byView['formula']!.get(elementId)!;
    for (const entry of catalog) {
      const articleEntry = article.find((candidate) => candidate.prop === entry.prop)!;
      const formulaEntry = formula.find((candidate) => candidate.prop === entry.prop)!;
      if (
        articleEntry.winningSource !== entry.winningSource ||
        formulaEntry.winningSource !== entry.winningSource ||
        articleEntry.effectiveValue !== entry.effectiveValue ||
        formulaEntry.effectiveValue !== entry.effectiveValue
      ) {
        details.push({
          elementId,
          prop: entry.prop,
          catalog: { value: entry.effectiveValue, source: entry.winningSource },
          article: {
            value: articleEntry.effectiveValue,
            source: articleEntry.winningSource,
          },
          formula: {
            value: formulaEntry.effectiveValue,
            source: formulaEntry.winningSource,
          },
        });
      }
    }
  }

  return {
    flipElements: new Set(details.map((detail) => detail.elementId)).size,
    details,
  };
}
