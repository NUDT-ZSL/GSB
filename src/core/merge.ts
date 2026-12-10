import type {
  FragmentAnalysis,
  MergedLineage,
  MergedTextEntry,
} from './types.js';

interface EntryKey {
  key: string;
  entry: MergedTextEntry;
  count: number;
}

function locationKey(item: FragmentAnalysis['attribution']['items'][number]): string {
  const canonicalOwner = item.ownerKey.split(':').slice(1).join(':');
  return [item.kind, item.text, item.href ?? '', canonicalOwner, item.cellPath, item.rowSegment].join('\u001f');
}

export function mergeLineages(accepted: FragmentAnalysis[]): MergedLineage[] {
  const groups = new Map<string, FragmentAnalysis[]>();
  for (const analysis of accepted) {
    const key = analysis.input.lineageId;
    const group = groups.get(key) ?? [];
    group.push(analysis);
    groups.set(key, group);
  }

  const merged: MergedLineage[] = [];
  for (const [lineageId, analyses] of groups) {
    const representative = analyses[0];
    const ancestorBranch = representative.input.ancestorBranch;
    const sourceFragmentIds = analyses.map((analysis) => analysis.input.id);
    const entryMap = new Map<string, EntryKey>();
    let totalItemOccurrences = 0;

    for (const analysis of analyses) {
      for (const item of analysis.attribution.items) {
        if (item.kind !== 'text' && item.kind !== 'link') continue;
        totalItemOccurrences += 1;
        const key = locationKey(item);
        const existing = entryMap.get(key);
        if (existing) {
          existing.count += 1;
          if (!existing.entry.sourceFragmentIds.includes(analysis.input.id)) {
            existing.entry.sourceFragmentIds.push(analysis.input.id);
          }
          existing.entry.occurrenceCount = existing.count;
        } else {
          const entry: MergedTextEntry = {
            text: item.text,
            kind: item.kind,
            href: item.href,
            ownerKey: item.ownerKey,
            cellPath: item.cellPath,
            rowSegment: item.rowSegment,
            role: item.role,
            sourceFragmentIds: [analysis.input.id],
            occurrenceCount: 1,
          };
          entryMap.set(key, { key, entry, count: 1 });
        }
      }
    }

    const uniqueEntries = [...entryMap.values()].map((value) => value.entry);
    const pathAnnotations = [...new Set(uniqueEntries.map((entry) => `${entry.rowSegment} → ${entry.cellPath} [${entry.role}]`))];
    const duplicateRemovedCount = Math.max(0, totalItemOccurrences - uniqueEntries.length);

    merged.push({
      lineageId,
      ancestorBranch,
      sourceFragmentIds,
      duplicateGroup: analyses.length > 1 ? `DUP-${lineageId}` : undefined,
      mergedHtml: representative.canonicalHtml,
      uniqueEntries,
      uniqueTextCount: uniqueEntries.filter((entry) => entry.kind === 'text').length,
      duplicateRemovedCount,
      pathAnnotations,
    });
  }

  return merged.sort((a, b) => a.lineageId.localeCompare(b.lineageId, 'zh-Hans-CN'));
}

export function summarizeDuplicateGroups(merged: MergedLineage[]): BatchResultLike['duplicateGroups'] {
  return merged
    .filter((lineage) => lineage.sourceFragmentIds.length > 1)
    .map((lineage) => ({
      lineageId: lineage.lineageId,
      groupId: lineage.duplicateGroup ?? `DUP-${lineage.lineageId}`,
      sourceFragmentIds: lineage.sourceFragmentIds,
      unionTextCount: new Set(lineage.uniqueEntries.filter((entry) => entry.kind === 'text').map((entry) => entry.text)).size,
      mergedTextCount: lineage.uniqueTextCount,
      duplicateOccurrencesRemoved: lineage.duplicateRemovedCount,
    }));
}

interface BatchResultLike {
  duplicateGroups: Array<{
    lineageId: string;
    groupId: string;
    sourceFragmentIds: string[];
    unionTextCount: number;
    mergedTextCount: number;
    duplicateOccurrencesRemoved: number;
  }>;
}
