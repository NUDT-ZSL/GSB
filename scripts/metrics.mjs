export function median(values) {
  const sorted = [...values].filter(Number.isFinite).sort((a, b) => a - b);
  if (sorted.length === 0) return null;
  const middle = Math.floor(sorted.length / 2);
  if (sorted.length % 2 === 1) return sorted[middle];
  return (sorted[middle - 1] + sorted[middle]) / 2;
}

export function mean(values) {
  const valid = values.filter(Number.isFinite);
  return valid.length ? valid.reduce((sum, value) => sum + value, 0) / valid.length : null;
}

export function round(value, digits = 4) {
  if (value === null || value === undefined || !Number.isFinite(value)) return null;
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

export function summarizeRecords(records) {
  const counts = { cache_hit: 0, conditional_revalidation: 0, full_download: 0, failed: 0, unknown: 0 };
  const bytesByBehavior = { cache_hit: 0, conditional_revalidation: 0, full_download: 0, failed: 0, unknown: 0 };
  let downloadedBodyBytes = 0;
  let networkTransferBytes = 0;
  for (const record of records) {
    counts[record.behavior] = (counts[record.behavior] ?? 0) + 1;
    bytesByBehavior[record.behavior] = (bytesByBehavior[record.behavior] ?? 0) + (record.downloadedBodyBytes ?? 0);
    downloadedBodyBytes += record.downloadedBodyBytes ?? 0;
    networkTransferBytes += record.transferSize ?? record.cdpEncodedDataLength ?? 0;
  }
  const total = records.length;
  const reusableCount = counts.cache_hit + counts.conditional_revalidation;
  return {
    totalRequests: total,
    counts,
    bytesByBehavior,
    downloadedBodyBytes,
    networkTransferBytes,
    directCacheHitRate: total ? counts.cache_hit / total : 0,
    reusableValidationHitRate: total ? reusableCount / total : 0,
    conditionalValidationCount: counts.conditional_revalidation,
    fullDownloadCount: counts.full_download,
  };
}

export function normalizeVersion(value) {
  return String(value ?? "").replace(/^v/i, "").trim();
}

export function byteRatioLimit(max, medianValue) {
  if (!Number.isFinite(medianValue) || medianValue === 0) return null;
  return max / medianValue;
}
