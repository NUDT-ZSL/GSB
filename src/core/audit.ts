import type { AuditRecord, BatchFile, BatchRunResult } from './types.js';

export function buildAuditRecords(
  batch: BatchFile,
  run: BatchRunResult,
  runId: string,
  recordedAt: string,
): AuditRecord[] {
  return run.decisions.map((decision) => ({
    auditId: `AUD-${batch.batchId}-${decision.packageId}-${runId}`,
    runId,
    batchId: batch.batchId,
    shift: batch.shift,
    operator: batch.operator,
    recordedAt,
    packageId: decision.packageId,
    workOrderId: decision.workOrderId,
    verdict: decision.verdict,
    acceptedRepresentationId: decision.selectedRepresentationId,
    acceptedMimeType: decision.selectedMimeType,
    selectedKind: decision.selectedKind,
    sourceDeclared: decision.sourceDeclared,
    sourceSystemId: decision.sourceSystemId,
    sourceLabel: decision.sourceLabel,
    description: decision.fields.description,
    locationCode: decision.fields.locationCode,
    appointmentSlot: decision.fields.appointmentSlot,
    linkDestinations: decision.links.map((link) => link.canonical),
    imageDestinations: decision.images.map((image) => image.canonical),
    contradictionCount: decision.contradictions.length,
    rejectLanding: decision.landing,
    contentHash: decision.contentHash,
    ruleVersion: decision.ruleVersion,
  }));
}

export function auditRecordsToJsonl(records: AuditRecord[]): string {
  return records.map((record) => JSON.stringify(record)).join('\n') + '\n';
}
