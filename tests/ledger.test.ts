import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { buildDataset } from "../src/core/samples.ts";
import { createDefaultFilters } from "../src/core/types.ts";
import {
  createEmptyLedger,
  findBatchViewIndex,
  ledgerStorageKey,
  ledgerToCsv,
  loadLedger,
  saveLedger,
  updateCursor,
  upsertReview,
} from "../src/core/ledger.ts";

describe("batch-keyed shift ledger", () => {
  const storage = new Map<string, string>();
  const originalWindow = globalThis.window;

  beforeEach(() => {
    storage.clear();
    globalThis.window = {
      localStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => void storage.set(key, value),
        removeItem: (key: string) => void storage.delete(key),
        clear: () => storage.clear(),
      },
    } as unknown as Window & typeof globalThis;
  });

  afterEach(() => {
    globalThis.window = originalWindow;
  });

  it("records required ledger fields and restores by stable batch id", () => {
    const base = buildDataset("base");
    const batch = base.batches[12] as (typeof base.batches)[number];
    let state = createEmptyLedger("base", createDefaultFilters());
    state = upsertReview(state, batch, 12, "approved", "曲线与备注一致");
    state = updateCursor(state, base.batches, 17);

    const entry = state.entries[batch.id];
    expect(entry).toMatchObject({
      batchId: batch.id,
      beanName: batch.beanName,
      process: batch.process,
      status: "approved",
      rowPosition: 13,
      handoffStartRow: 13,
      reviewNote: "曲线与备注一致",
    });
    expect(state.cursorBatchId).toBe(base.batches[17]?.id);
    expect(state.handoffStartIndex).toBe(17);

    saveLedger(state);
    const restored = loadLedger("base");
    expect(restored?.entries[batch.id]?.status).toBe("approved");
    expect(restored?.cursorBatchId).toBe(base.batches[17]?.id);
    expect(ledgerStorageKey("base")).toContain("base");
    expect(loadLedger("triple")).toBeNull();
  });

  it("resolves the same batch correctly after the sample expands to three rows", () => {
    const base = buildDataset("base");
    const triple = buildDataset("triple");
    const batch = base.batches[999] as (typeof base.batches)[number];
    expect(findBatchViewIndex(base.batches, batch.id)).toBe(999);
    expect(findBatchViewIndex(triple.batches, batch.id)).toBe(999);
    expect(triple.batches[999]?.beanName).toBe(batch.beanName);
  });

  it("exports a BOM-prefixed CSV with required Chinese columns", () => {
    const dataset = buildDataset("single");
    const batch = dataset.batches[0] as (typeof dataset.batches)[number];
    const state = upsertReview(createEmptyLedger("single", createDefaultFilters()), batch, 0, "review");
    const csv = ledgerToCsv(state);
    expect(csv.startsWith("\uFEFF")).toBe(true);
    expect(csv).toContain("批次编号,豆种,处理法,核对状态");
    expect(csv).toContain(batch.id);
    expect(csv).toContain(batch.beanName);
    expect(csv).toContain("需要复核");
  });
});
