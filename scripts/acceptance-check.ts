import { existsSync } from "node:fs";
import { pathFromRoot, readJson } from "../src/util.js";

const verdict = readJson<{
  approved: boolean;
  releaseDecision: string;
  checks: Array<{ id: string; passed: boolean; actual: string }>;
  metrics: Record<string, number | boolean>;
}>("artifacts/verdict.json");

const requiredFiles = [
  "artifacts/core-attribution-summary.json",
  "artifacts/link-attribution.jsonl",
  "artifacts/sanitization-comparison.jsonl",
  "artifacts/sanitization-comparison.html",
  "artifacts/browser-audit.json",
  "artifacts/browser-rounds.jsonl",
  "artifacts/browser-requests.jsonl",
  "artifacts/browser-clicks.jsonl",
  "artifacts/browser-field-checks.jsonl",
  "artifacts/benchmark.json",
  "artifacts/repeat-check.json",
  "artifacts/batch-rollback-plan.json",
  "artifacts/ACCEPTANCE_REPORT.md",
  "dist/app/BUILD_MANIFEST.json",
  "dist/app/index.html",
  "artifacts/map-topic-offline-package.tar.gz",
];

const missing = requiredFiles.filter((file) => !existsSync(pathFromRoot(file)));
const failedChecks = verdict.checks.filter((check) => !check.passed);
const m = verdict.metrics;
const numberMetric = (key: string): number => Number(m[key] ?? 0);
const hardThresholds =
  numberMetric("hardAgreementRate") >= 0.999 &&
  numberMetric("hardMismatchCount") === 0 &&
  numberMetric("browserFieldMismatches") === 0 &&
  numberMetric("browserClickFailures") === 0 &&
  numberMetric("browserLegalRetentionRate") >= 0.98 &&
  numberMetric("externalHostRequests") === 0 &&
  numberMetric("batchQuotaViolations") === 0 &&
  numberMetric("fragmentScriptEvents") === 0 &&
  numberMetric("processingRatio") <= 2 &&
  numberMetric("memoryGrowthElasticity") <= 1.5 &&
  m.repeatStable === true &&
  m.offlinePass === true;

console.log(`Acceptance verdict: ${verdict.releaseDecision}`);
console.log(`Checks: ${verdict.checks.length - failedChecks.length}/${verdict.checks.length} passed`);
console.log(`Key metrics: ${JSON.stringify(m, null, 2)}`);
if (missing.length > 0) {
  console.error(`Missing evidence files:\n${missing.join("\n")}`);
}
if (failedChecks.length > 0) {
  console.error(`Failed checks:\n${failedChecks.map((check) => `- ${check.id}: ${check.actual}`).join("\n")}`);
}
if (!verdict.approved || missing.length > 0 || failedChecks.length > 0 || !hardThresholds) {
  console.error("ACCEPTANCE CHECK FAILED");
  process.exit(1);
}
console.log("ACCEPTANCE CHECK PASSED");
