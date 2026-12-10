import { describe, expect, it } from "vitest";
import {
  computeRevealScroll,
  getWindowRange,
  percentile,
  rowHeightForWidth,
  summarizeDurations,
  TABLE_HEADER_HEIGHT,
} from "../src/core/geometry.ts";

describe("virtual table geometry", () => {
  it("uses desktop and tablet fixed row heights", () => {
    expect(rowHeightForWidth(1440)).toBe(92);
    expect(rowHeightForWidth(1024)).toBe(96);
    expect(rowHeightForWidth(820)).toBe(96);
  });

  it("renders a bounded overscan window for thousands of rows", () => {
    const range = getWindowRange({ scrollTop: 0, clientHeight: 900, rowHeight: 92, rowCount: 3000 });
    expect(range.start).toBe(0);
    expect(range.end).toBeLessThan(24);
    expect(range.end - range.start + 1).toBeLessThan(30);

    const middle = getWindowRange({ scrollTop: 120_000, clientHeight: 700, rowHeight: 112, rowCount: 9000 });
    expect(middle.start).toBeGreaterThan(1000);
    expect(middle.end - middle.start + 1).toBeLessThan(30);
  });

  it("returns an empty range for zero rows", () => {
    expect(getWindowRange({ scrollTop: 0, clientHeight: 800, rowHeight: 92, rowCount: 0 })).toEqual({
      firstVisible: -1,
      lastVisible: -1,
      start: -1,
      end: -1,
    });
  });

  it("reveals a target with minimal scrolling and clamps to maximum", () => {
    const scroll = computeRevealScroll({
      index: 0,
      scrollTop: 0,
      clientHeight: 800,
      rowHeight: 92,
      rowCount: 3000,
      placement: "nearest",
    });
    expect(scroll).toBe(0);

    const far = computeRevealScroll({
      index: 2999,
      scrollTop: 0,
      clientHeight: 800,
      rowHeight: 92,
      rowCount: 3000,
      placement: "nearest",
    });
    const maximum = TABLE_HEADER_HEIGHT + 3000 * 92 - 800;
    expect(far).toBe(maximum);
  });

  it("computes p95 and per-hundred over-threshold counts", () => {
    const values = Array.from({ length: 100 }, (_, index) => (index === 99 ? 420 : 10 + index * 0.1));
    const summary = summarizeDurations(values, 32, 300);
    expect(summary.p95).toBeGreaterThanOrEqual(19.4);
    expect(summary.max).toBe(420);
    expect(summary.overThresholdCount).toBe(1);
    expect(summary.perHundredOverThreshold).toBeCloseTo(1 / 3, 5);
    expect(percentile([1, 2, 3, 4], 0.95)).toBe(4);
  });
});
