import { adjudicateFragment, authorityForOrigin } from './adjudicate';
import { CATEGORY_DEFS } from './dialect';
import type {
  Authority,
  CategoryKey,
  CategoryRow,
  CorpusFragment,
  MergeReport,
  Verdict,
} from './types';

export interface MergeOptions {
  datasetId?: string;
  authority?: Authority;
  origin?: string;
}

export function mergeFragments(
  fragments: Pick<CorpusFragment, 'id' | 'raw'>[],
  options: MergeOptions = {},
): MergeReport {
  const started = performance.now();
  const authority =
    options.authority ??
    (options.origin ? authorityForOrigin(options.origin) : undefined) ??
    authorityForOrigin('http://127.0.0.1:43219');
  const datasetId = options.datasetId ?? 'inline';

  const verdicts: Record<string, Verdict> = {};
  const groups = new Map<CategoryKey, string[]>();

  for (const fragment of fragments) {
    const verdict = adjudicateFragment(fragment.id, fragment.raw, authority);
    verdicts[fragment.id] = verdict;
    if (verdict.decision === 'block' && verdict.categoryKey) {
      const list = groups.get(verdict.categoryKey) ?? [];
      list.push(fragment.id);
      groups.set(verdict.categoryKey, list);
    }
  }

  const classOrder: Record<string, number> = {
    'attribute-injection': 0,
    'protocol-variant': 1,
    'escaped-insertion': 2,
    'nested-reference': 3,
  };

  const categories: CategoryRow[] = [...groups.entries()]
    .map(([key, ids]) => {
      const def = CATEGORY_DEFS[key];
      return {
        key,
        cls: def.cls,
        label: def.label,
        reason: def.reason,
        fixHint: def.fixHint,
        count: ids.length,
        fragmentIds: [...ids].sort(),
      };
    })
    .sort((a, b) => {
      const classDelta = classOrder[a.cls] - classOrder[b.cls];
      if (classDelta !== 0) return classDelta;
      return a.key.localeCompare(b.key);
    });

  const categoryByFragment: Record<string, CategoryKey> = {};
  for (const row of categories) {
    for (const id of row.fragmentIds) categoryByFragment[id] = row.key;
  }

  const all = Object.values(verdicts);
  const blocked = all.filter((v) => v.decision === 'block').length;
  const accepted = all.length - blocked;

  return {
    datasetId,
    total: all.length,
    accepted,
    blocked,
    verdicts,
    categories,
    categoryByFragment,
    editorialVerdict: blocked === 0 ? 'PRINT_READY' : 'RETURN_TO_ARTIST',
    coreMergeMs: Number((performance.now() - started).toFixed(3)),
  };
}

export function decisionSignature(report: MergeReport): string {
  return Object.keys(report.verdicts)
    .sort()
    .map((id) => {
      const v = report.verdicts[id];
      return `${id}:${v.decision}:${v.categoryKey ?? ''}:${v.visibleText ?? ''}`;
    })
    .join('\n');
}

export function shuffled<T>(items: T[], seed: number): T[] {
  const result = [...items];
  let state = seed >>> 0;
  const random = (): number => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  for (let i = result.length - 1; i > 0; i -= 1) {
    const j = Math.floor(random() * (i + 1));
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}
