import { contentDigest, stableStringify } from "./canonical.js";
import type { Manuscript } from "./types.js";
import { detectHostileMarkers } from "./security.js";
import { allStringValues } from "./structure.js";

export const MAX_BATCH_ITEMS = 256;
export const MAX_FINDINGS_PER_DECISION = 12;

export interface BatchConflict {
  manuscriptId: string;
  keptDigest: string;
  discardedDigest: string;
  reason: "duplicate-id-different-content";
}

export interface CanonicalBatch {
  manuscripts: Manuscript[];
  duplicateCount: number;
  conflicts: BatchConflict[];
  capReached: boolean;
}

export function manuscriptDigest(manuscript: Manuscript): string {
  return contentDigest(manuscript);
}

export function hostileCodes(manuscript: Manuscript): string[] {
  const declared = (manuscript.hostileMarkers ?? []).flatMap((marker) =>
    detectHostileMarkers(marker),
  );
  const scanned = allStringValues(manuscript).flatMap((value) =>
    detectHostileMarkers(value),
  );
  return [...new Set([...declared, ...scanned])].sort();
}

export function canonicalizeBatch(input: Manuscript[]): CanonicalBatch {
  const entries = input.map((manuscript) => ({
    manuscript,
    digest: manuscriptDigest(manuscript),
    canonical: stableStringify(manuscript),
  }));
  entries.sort((left, right) => {
    const byId = left.manuscript.id.localeCompare(right.manuscript.id);
    if (byId !== 0) {
      return byId;
    }
    return left.digest.localeCompare(right.digest);
  });

  const unique = new Map<string, (typeof entries)[number]>();
  const conflicts: BatchConflict[] = [];
  let duplicateCount = 0;
  for (const entry of entries) {
    const existing = unique.get(entry.manuscript.id);
    if (!existing) {
      unique.set(entry.manuscript.id, entry);
      continue;
    }
    if (existing.digest === entry.digest) {
      duplicateCount += 1;
      continue;
    }
    conflicts.push({
      manuscriptId: entry.manuscript.id,
      keptDigest: existing.digest,
      discardedDigest: entry.digest,
      reason: "duplicate-id-different-content",
    });
    duplicateCount += 1;
  }

  const all = [...unique.values()]
    .map(({ manuscript }) => manuscript)
    .sort((left, right) => left.id.localeCompare(right.id));
  return {
    manuscripts: all.slice(0, MAX_BATCH_ITEMS),
    duplicateCount,
    conflicts,
    capReached: all.length > MAX_BATCH_ITEMS,
  };
}
