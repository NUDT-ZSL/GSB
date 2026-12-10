import type { FilterState, ReviewStatus, RoastBatch, SampleProfile } from "./types.ts";

export interface LedgerEntry {
  batchId: string;
  beanName: string;
  process: string;
  status: ReviewStatus;
  rowPosition: number;
  handoffStartRow: number;
  reviewNote: string;
  updatedAt: string;
}

export interface LedgerState {
  version: 1;
  profile: SampleProfile;
  filters: FilterState;
  cursorBatchId: string | null;
  cursorViewIndex: number | null;
  handoffStartIndex: number;
  entries: Record<string, LedgerEntry>;
  updatedAt: string;
}

const STORAGE_PREFIX = "roast-review-workbench:ledger:v1:";

export function ledgerStorageKey(profile: SampleProfile): string {
  return `${STORAGE_PREFIX}${profile}`;
}

export function createEmptyLedger(profile: SampleProfile, filters: FilterState): LedgerState {
  return {
    version: 1,
    profile,
    filters: { ...filters },
    cursorBatchId: null,
    cursorViewIndex: null,
    handoffStartIndex: 0,
    entries: {},
    updatedAt: new Date(0).toISOString(),
  };
}

export function loadLedger(profile: SampleProfile): LedgerState | null {
  try {
    const raw = window.localStorage.getItem(ledgerStorageKey(profile));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<LedgerState>;
    if (parsed.version !== 1 || parsed.profile !== profile || !parsed.entries || typeof parsed.entries !== "object") {
      return null;
    }
    return parsed as LedgerState;
  } catch {
    return null;
  }
}

export function loadLedgerWithSharedEntries(profile: SampleProfile, fallbackFilters: FilterState): LedgerState {
  const own = loadLedger(profile) ?? createEmptyLedger(profile, fallbackFilters);
  try {
    const storage = window.localStorage;
    if (typeof storage.key !== "function" || typeof storage.length !== "number") return own;
    for (let index = 0; index < storage.length; index += 1) {
      const key = storage.key(index);
      if (!key?.startsWith(STORAGE_PREFIX) || key === ledgerStorageKey(profile)) continue;
      const raw = storage.getItem(key);
      if (!raw) continue;
      const other = JSON.parse(raw) as Partial<LedgerState>;
      if (other.version !== 1 || !other.entries || typeof other.entries !== "object") continue;
      for (const [batchId, entry] of Object.entries(other.entries)) {
        if (!own.entries[batchId]) own.entries[batchId] = entry as LedgerEntry;
      }
    }
  } catch {
    // Cross-profile merging is an enhancement; the current profile ledger remains usable.
  }
  return own;
}

export function saveLedger(state: LedgerState): boolean {
  try {
    window.localStorage.setItem(ledgerStorageKey(state.profile), JSON.stringify(state));
    return true;
  } catch {
    return false;
  }
}

export function findBatchViewIndex(rows: readonly RoastBatch[], batchId: string | null): number {
  if (!batchId) return -1;
  return rows.findIndex((batch) => batch.id === batchId);
}

export function updateCursor(
  state: LedgerState,
  rows: readonly RoastBatch[],
  viewIndex: number,
): LedgerState {
  const batch = rows[viewIndex];
  if (!batch) {
    return { ...state, cursorBatchId: null, cursorViewIndex: null, handoffStartIndex: 0 };
  }
  return {
    ...state,
    cursorBatchId: batch.id,
    cursorViewIndex: viewIndex,
    handoffStartIndex: viewIndex,
    updatedAt: new Date().toISOString(),
  };
}

export function upsertReview(
  state: LedgerState,
  batch: RoastBatch,
  viewIndex: number,
  status: ReviewStatus,
  reviewNote = "",
): LedgerState {
  const now = new Date().toISOString();
  const entry: LedgerEntry = {
    batchId: batch.id,
    beanName: batch.beanName,
    process: batch.process,
    status,
    rowPosition: viewIndex + 1,
    handoffStartRow: viewIndex + 1,
    reviewNote,
    updatedAt: now,
  };
  return {
    ...state,
    cursorBatchId: batch.id,
    cursorViewIndex: viewIndex,
    handoffStartIndex: viewIndex,
    entries: { ...state.entries, [batch.id]: entry },
    updatedAt: now,
  };
}

export function ledgerEntryCount(state: LedgerState, status?: ReviewStatus): number {
  const entries = Object.values(state.entries);
  return status ? entries.filter((entry) => entry.status === status).length : entries.length;
}

export function ledgerToCsv(state: LedgerState): string {
  const header = ["批次编号", "豆种", "处理法", "核对状态", "行位置", "交接起始行", "核对备注", "更新时间"];
  const statusLabels: Record<ReviewStatus, string> = {
    pending: "未核对",
    approved: "核对通过",
    review: "需要复核",
    returned: "异常退回",
  };
  const escapeCsv = (value: string | number): string => {
    const text = String(value);
    return /[",\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
  };
  const lines = [header.join(",")];
  for (const entry of Object.values(state.entries).sort((a, b) => a.rowPosition - b.rowPosition)) {
    lines.push(
      [
        entry.batchId,
        entry.beanName,
        entry.process,
        statusLabels[entry.status],
        entry.rowPosition,
        entry.handoffStartRow,
        entry.reviewNote,
        entry.updatedAt,
      ]
        .map(escapeCsv)
        .join(","),
    );
  }
  return `\uFEFF${lines.join("\n")}\n`;
}
