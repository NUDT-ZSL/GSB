import type { BlockedEntrySummary, ExitConclusion, PackageDecision, CarrierId } from './types.js';
import { CARRIER_LABELS } from './types.js';

function toBlockedEntry(decision: PackageDecision): BlockedEntrySummary {
  const landing = decision.landing;
  const reasonText = decision.reasons.join('、');
  const offending = landing?.offending.map((entry) => entry.value).filter(Boolean).slice(0, 3).join('；') ?? '';
  const carrierText = (landing?.carriers ?? [])
    .map((carrier) => CARRIER_LABELS[carrier as CarrierId] ?? carrier)
    .join('、');
  return {
    packageId: decision.packageId,
    workOrderId: decision.workOrderId,
    representationId: landing?.representationId ?? decision.selectedRepresentationId,
    mimeType: landing?.mimeType ?? decision.selectedMimeType,
    primaryCarrier: landing?.primaryCarrier ?? null,
    carriers: landing?.carriers ?? [],
    reasons: decision.reasons,
    summary: `[${reasonText}] 问题表示 ${landing?.representationId ?? '?'}（${landing?.mimeType ?? '?'}）`
      + ` 退回落点：${carrierText || '未指定承载位置'}${offending ? `；越界值：${offending}` : ''}`,
  };
}

function buildExit(
  exitId: ExitConclusion['exitId'],
  title: string,
  decisions: PackageDecision[],
): ExitConclusion {
  const accepted = decisions.filter((decision) => decision.verdict === 'accept');
  const blocked = decisions.filter((decision) => decision.verdict === 'reject');
  const blockedEntries = blocked.map(toBlockedEntry);
  const go = blocked.length === 0;
  return {
    exitId,
    title,
    go,
    total: decisions.length,
    accepted: accepted.length,
    blocked: blocked.length,
    releasedPackageIds: accepted.map((decision) => decision.packageId),
    blockedEntries,
    statement: go
      ? `本班 ${accepted.length} 个粘贴包逐包裁定均为可采信，${title}放行 ${accepted.length} 条工单内容。`
      : `本班 ${blocked.length} 个粘贴包裁定需退回，${title}不予放行；${accepted.length} 个可采信包不受影响，越界条目须退回更正后重新粘贴。`,
  };
}

export interface ShiftConclusions {
  noteDelivery: ExitConclusion;
  announcementSync: ExitConclusion;
  consistent: boolean;
}

export function buildShiftConclusions(decisions: PackageDecision[]): ShiftConclusions {
  const noteDelivery = buildExit('note-delivery', '备注交付班组出口', decisions);
  const announcementSync = buildExit('announcement-sync', '对外公告同步出口', decisions);
  const consistent =
    noteDelivery.blockedEntries.every((entry) =>
      decisions.find((decision) => decision.packageId === entry.packageId)?.verdict === 'reject')
    && announcementSync.blockedEntries.every((entry) =>
      decisions.find((decision) => decision.packageId === entry.packageId)?.verdict === 'reject')
    && noteDelivery.releasedPackageIds.every((id) =>
      decisions.find((decision) => decision.packageId === id)?.verdict === 'accept')
    && announcementSync.releasedPackageIds.every((id) =>
      decisions.find((decision) => decision.packageId === id)?.verdict === 'accept');
  return { noteDelivery, announcementSync, consistent };
}
