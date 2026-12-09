/**
 * 有界观测留档：
 * - 仅对「被退回片段」与「存在对外请求的片段」保留逐条明细；
 * - 明细总量受 MAX_DETAIL 封顶（环形覆盖最旧条目），不随可疑片段数量无界增长；
 * - 其余片段仅保留聚合计数，不落全量明细。
 */

export const MAX_DETAIL = 200;

export interface ArchiveEntry {
  id: string;
  threat: string;
  verdict: 'pass' | 'reject';
  /** 纯网络观测合成条目（未归因到具体片段），不计入片段退回统计。 */
  networkOnly?: boolean;
  reasons: Array<{
    kind: string;
    selector: string;
    declared: string;
    parsed: string;
    reason: string;
    offendingLayer?: number;
  }>;
  externalRequests: Array<{ url: string; method: string; resourceType: string }>;
}

export interface ArchiveSummary {
  retainedDetailCount: number;
  droppedDetailCount: number;
  rejectedCount: number;
  externalRequestFragmentCount: number;
  passOnlyCount: number;
  maxDetailLimit: number;
}

export class BoundedArchive {
  private details: ArchiveEntry[] = [];
  private dropped = 0;
  private rejected = 0;
  private externalFragments = new Set<string>();
  private passOnly = 0;

  add(entry: ArchiveEntry): void {
    if (entry.verdict === 'reject' && !entry.networkOnly) this.rejected += 1;
    if (entry.externalRequests.length > 0) this.externalFragments.add(entry.id);
    const needsDetail = entry.verdict === 'reject' || entry.externalRequests.length > 0;
    if (!needsDetail) {
      this.passOnly += 1;
      return;
    }
    if (this.details.length >= MAX_DETAIL) {
      this.details.shift();
      this.dropped += 1;
    }
    this.details.push(entry);
  }

  get entries(): ArchiveEntry[] {
    return this.details;
  }

  summary(): ArchiveSummary {
    return {
      retainedDetailCount: this.details.length,
      droppedDetailCount: this.dropped,
      rejectedCount: this.rejected,
      externalRequestFragmentCount: this.externalFragments.size,
      passOnlyCount: this.passOnly,
      maxDetailLimit: MAX_DETAIL,
    };
  }
}
