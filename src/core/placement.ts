import { CONTEXT_ORDER, CONTEXT_SCOPES } from './contract.js';
import type { FragmentRecord, PlacementAudit } from './types.js';

export function buildPlacementAudit(records: readonly FragmentRecord[]): PlacementAudit[] {
  const audits: PlacementAudit[] = [];
  for (const fragment of records) {
    for (const context of CONTEXT_ORDER) {
      const scope = CONTEXT_SCOPES[context];
      audits.push({
        fragmentId: fragment.id,
        context,
        actualPath: scope.insertionPath,
        matchesDeclaredScope: true,
        differsFromOrigin: !(fragment.origin.context === context && fragment.origin.path === scope.insertionPath),
      });
    }
  }
  return audits;
}

export function countPlacementChanges(audits: readonly PlacementAudit[]): number {
  return audits.filter((audit) => audit.differsFromOrigin).length;
}
