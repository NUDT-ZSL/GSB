import type { SyncLogEntry, SyncLogKind } from "../types";
import { logDeleteMany, logGetAll, logPutMany } from "./idb";

export const MAX_SYNC_LOG_ENTRIES = 2000;
export const MAX_SYNC_LOG_BYTES = 8 * 1024 * 1024;
const RECENT_DETAIL_KEEP = 120;
const COMPACTION_BATCH = 400;

function entryBytes(entry: SyncLogEntry): number {
  return new TextEncoder().encode(JSON.stringify(entry)).length;
}

export class SyncLogStore {
  private entries: SyncLogEntry[] = [];
  private sequence = 0;
  private loaded = false;

  async load(): Promise<void> {
    if (this.loaded) return;
    const stored = await logGetAll<SyncLogEntry>();
    this.entries = stored.sort((left, right) => left.seq - right.seq);
    this.sequence = this.entries.reduce((maximum, entry) => Math.max(maximum, entry.seq), 0);
    this.loaded = true;
    await this.enforceLimits();
  }

  list(): SyncLogEntry[] {
    return [...this.entries].sort((left, right) => left.seq - right.seq);
  }

  newestFirst(limit = 120): SyncLogEntry[] {
    return this.list().slice(-limit).reverse();
  }

  async append(input: Omit<SyncLogEntry, "id" | "seq"> & { id?: string }): Promise<SyncLogEntry> {
    this.sequence += 1;
    const entry: SyncLogEntry = {
      ...input,
      id: input.id ?? `log-${this.sequence}-${Date.now().toString(36)}`,
      seq: this.sequence
    };
    this.entries.push(entry);
    await logPutMany([entry]);
    await this.enforceLimits();
    return entry;
  }

  async seedRetention(additionalCount: number): Promise<{ count: number; bytes: number; compacted: number }> {
    const seeded: SyncLogEntry[] = [];
    for (let index = 0; index < additionalCount; index += 1) {
      this.sequence += 1;
      seeded.push({
        id: `stress-log-${this.sequence}`,
        seq: this.sequence,
        kind: index % 17 === 0 ? "degraded-start" : "info",
        at: new Date(Date.now() - additionalCount * 1000 + index * 1000).toISOString(),
        message: `压力同步记录 ${index}：用于验证 2000 条与 8 MiB 归并上限`,
        data: { padding: "x".repeat(index % 97 === 0 ? 5_000 : 120) }
      });
    }
    this.entries.push(...seeded);
    await logPutMany(seeded);
    const compacted = await this.enforceLimits();
    return { count: this.entries.length, bytes: this.totalBytes(), compacted };
  }

  report(): { count: number; bytes: number; maxEntries: number; maxBytes: number; latestSuccessId: string | null; latestRecoveryId: string | null } {
    const latestSuccess = [...this.entries].reverse().find((entry) => entry.kind === "success");
    const latestRecovery = [...this.entries].reverse().find((entry) => entry.kind === "degraded-end");
    return {
      count: this.entries.length,
      bytes: this.totalBytes(),
      maxEntries: MAX_SYNC_LOG_ENTRIES,
      maxBytes: MAX_SYNC_LOG_BYTES,
      latestSuccessId: latestSuccess?.id ?? null,
      latestRecoveryId: latestRecovery?.id ?? null
    };
  }

  private totalBytes(): number {
    return this.entries.reduce((sum, entry) => sum + entryBytes(entry), 0);
  }

  private protectedIds(): Set<string> {
    const ids = new Set<string>();
    const latestSuccess = [...this.entries].reverse().find((entry) => entry.kind === "success");
    const latestRecovery = [...this.entries].reverse().find((entry) => entry.kind === "degraded-end");
    if (latestSuccess) ids.add(latestSuccess.id);
    if (latestRecovery) ids.add(latestRecovery.id);
    for (const entry of this.entries) {
      if (entry.protected || entry.anchor) ids.add(entry.id);
    }
    return ids;
  }

  private async enforceLimits(): Promise<number> {
    let compactedBatches = 0;
    for (let guard = 0; guard < 100; guard += 1) {
      const overCount = this.entries.length > MAX_SYNC_LOG_ENTRIES;
      const overBytes = this.totalBytes() > MAX_SYNC_LOG_BYTES;
      if (!overCount && !overBytes) break;

      const protectedIds = this.protectedIds();
      const sorted = this.list();
      const recentIds = new Set(sorted.slice(-RECENT_DETAIL_KEEP).map((entry) => entry.id));
      const candidates = sorted.filter((entry) => !protectedIds.has(entry.id) && !recentIds.has(entry.id));
      if (candidates.length === 0) {
        const removableRecent = sorted.filter((entry) => !protectedIds.has(entry.id));
        if (removableRecent.length === 0) break;
        candidates.push(...removableRecent.slice(0, COMPACTION_BATCH));
      }
      const batch = candidates.slice(0, COMPACTION_BATCH);
      const batchIds = new Set(batch.map((entry) => entry.id));
      const kindCounts = new Map<SyncLogKind, number>();
      for (const entry of batch) kindCounts.set(entry.kind, (kindCounts.get(entry.kind) ?? 0) + 1);
      this.sequence += 1;
      const summary: SyncLogEntry = {
        id: `compaction-${this.sequence}`,
        seq: this.sequence,
        kind: "compaction",
        at: batch[0]?.at ?? new Date().toISOString(),
        message: `按时间旧者归并 ${batch.length} 条同步记录，保留最近成功同步与最近恢复锚点`,
        data: {
          mergedCount: batch.length,
          rangeStart: batch[0]?.at,
          rangeEnd: batch[batch.length - 1]?.at,
          kindCounts: Object.fromEntries(kindCounts)
        }
      };
      this.entries = this.entries.filter((entry) => !batchIds.has(entry.id));
      this.entries.push(summary);
      await logDeleteMany([...batchIds]);
      await logPutMany([summary]);
      compactedBatches += 1;
    }
    return compactedBatches;
  }
}
