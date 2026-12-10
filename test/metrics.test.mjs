import test from "node:test";
import assert from "node:assert/strict";
import { median, summarizeRecords, normalizeVersion, byteRatioLimit } from "../scripts/metrics.mjs";

test("median handles even and odd samples", () => {
  assert.equal(median([3, 1, 2]), 2);
  assert.equal(median([1, 2, 3, 4]), 2.5);
  assert.equal(median([]), null);
});

test("record summary classifies bytes and hit counts", () => {
  const summary = summarizeRecords([
    { behavior: "cache_hit", downloadedBodyBytes: 0, transferSize: 0 },
    { behavior: "conditional_revalidation", downloadedBodyBytes: 0, transferSize: 312 },
    { behavior: "full_download", downloadedBodyBytes: 1000, transferSize: 1400 },
  ]);
  assert.equal(summary.totalRequests, 3);
  assert.equal(summary.counts.cache_hit, 1);
  assert.equal(summary.counts.conditional_revalidation, 1);
  assert.equal(summary.downloadedBodyBytes, 1000);
  assert.equal(summary.directCacheHitRate, 1 / 3);
  assert.equal(summary.reusableValidationHitRate, 2 / 3);
});

test("version normalization accepts v prefix", () => {
  assert.equal(normalizeVersion("v1.1.0"), "1.1.0");
  assert.equal(normalizeVersion("V2.0.0"), "2.0.0");
  assert.equal(normalizeVersion(null), "");
});

test("session byte ratio is stable for deterministic builds", () => {
  const values = [248123, 248123, 248123, 248123, 248123, 248123];
  const ratio = byteRatioLimit(Math.max(...values), median(values));
  assert.equal(ratio, 1);
  assert.ok(ratio <= 1.3);
});
