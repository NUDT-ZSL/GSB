import type { CatalogEntry, FragmentRecord } from './types.js';

export interface ExpandedCorpus {
  fragments: FragmentRecord[];
  catalogEntries: CatalogEntry[];
}

export function expandCorpusForScale(
  fragments: readonly FragmentRecord[],
  catalogEntries: readonly CatalogEntry[],
  factor = 3,
): ExpandedCorpus {
  const expandedFragments: FragmentRecord[] = [];
  const expandedCatalogEntries: CatalogEntry[] = [];

  for (let copy = 0; copy < factor; copy += 1) {
    const suffix = copy === 0 ? '' : `-S${copy + 1}`;
    const fragmentIdMap = new Map<string, string>();

    for (const fragment of fragments) {
      const expandedId = `${fragment.id}${suffix}`;
      fragmentIdMap.set(fragment.id, expandedId);
      const values = { ...fragment.values };
      if (Object.prototype.hasOwnProperty.call(values, 'fragmentId')) {
        values.fragmentId = expandedId;
      }
      expandedFragments.push({
        ...fragment,
        id: expandedId,
        values,
        origin: { ...fragment.origin, order: fragment.origin.order + copy * 10_000 },
      });
    }

    for (const entry of catalogEntries) {
      expandedCatalogEntries.push({
        ...entry,
        id: `${entry.id}${suffix}`,
        fragmentId: fragmentIdMap.get(entry.fragmentId) ?? entry.fragmentId,
        order: entry.order + copy * 1_000,
      });
    }
  }

  return { fragments: expandedFragments, catalogEntries: expandedCatalogEntries };
}
