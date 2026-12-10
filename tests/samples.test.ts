import { describe, expect, it } from "vitest";
import { buildDataset, createBatch } from "../src/core/samples.ts";
import { SAMPLE_COUNTS } from "../src/core/types.ts";

describe("deterministic roast samples", () => {
  it("provides empty, single and thousands/triple shapes", () => {
    for (const profile of ["empty", "single", "base", "triple"] as const) {
      const dataset = buildDataset(profile);
      expect(dataset.count).toBe(SAMPLE_COUNTS[profile]);
      expect(dataset.batches).toHaveLength(SAMPLE_COUNTS[profile]);
      expect(dataset.seed).toBe(20261211);
    }
  });

  it("includes multibyte Chinese bean names and notes longer than 300 characters", () => {
    const single = buildDataset("single");
    const batch = single.batches[0];
    expect(batch).toBeDefined();
    expect(batch?.beanName).toMatch(/[\u4e00-\u9fff]/);
    expect(batch?.note.length).toBeGreaterThanOrEqual(300);
    expect(batch?.longNote).toBe(true);

    const base = buildDataset("base");
    expect(base.longNoteCount).toBeGreaterThanOrEqual(20);
    expect(base.batches.some((item) => item.note.length >= 300)).toBe(true);
    expect(base.batches[999]?.note.length).toBeGreaterThanOrEqual(300);
  });

  it("keeps every batch id unique and stable when row count expands", () => {
    const base = buildDataset("base");
    const triple = buildDataset("triple");
    const baseIds = base.batches.map((batch) => batch.id);
    expect(new Set(baseIds).size).toBe(baseIds.length);
    expect(triple.batches.slice(0, base.batches.length).map((batch) => batch.id)).toEqual(baseIds);
    expect(triple.batches).toHaveLength(9000);
    expect(new Set(triple.batches.map((batch) => batch.id)).size).toBe(9000);
  });

  it("derives weight and curve fields consistently", () => {
    for (const index of [0, 1, 7, 137, 999, 2499, 2999]) {
      const batch = createBatch(index);
      const expectedRoasted = Math.round(batch.greenWeightKg * (1 - batch.dehydrationRatePct / 100) * 100) / 100;
      expect(batch.roastedWeightKg).toBeCloseTo(expectedRoasted, 2);
      expect(batch.dehydrationRatePct).toBeGreaterThan(0);
      expect(batch.flavorScore).toBeGreaterThanOrEqual(80);
      expect(batch.curveTemperatures.length).toBeGreaterThanOrEqual(13);
      expect(batch.curveTemperatures.every((temperature) => Number.isFinite(temperature))).toBe(true);
      expect(batch.curveTemperatures.at(-1)).toBeGreaterThan(batch.curveTemperatures[0] ?? 0);
      expect(batch.curveSummary).toContain("逐分钟豆温");
    }
  });

  it("sorts dates and exposes filter options", () => {
    const base = buildDataset("base");
    expect(base.dates).toEqual([...base.dates].sort());
    expect(base.dates.length).toBeGreaterThanOrEqual(30);
    expect(base.beanOptions.length).toBeGreaterThanOrEqual(10);
    expect(base.processOptions).toContain("水洗");
    expect(base.processOptions).toContain("蜜处理");
  });
});
