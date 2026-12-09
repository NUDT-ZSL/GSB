import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { runAudit } from "../src/auditor.js";
import { buildProject } from "../src/build.js";
import { stableStringify } from "../src/canonical.js";
import { applyLedger, loadLedger, saveLedger } from "../src/ledger.js";
import { baseBatch } from "../src/manuscripts.js";
import { finalizePublication } from "../src/publication.js";

const rootDir = process.cwd();
const batch = baseBatch();
const build = await buildProject({
  rootDir,
  distDir: join(rootDir, "dist"),
  batch,
});
const audit = await runAudit({
  rootDir,
  distDir: build.distDir,
  archiveDir: join(rootDir, "artifacts", "observations"),
  batch,
});
const ledgerPath = join(rootDir, "artifacts", "ledger.json");
const ledger = loadLedger(ledgerPath);
const ledgerResult = applyLedger(audit.report.decisions, ledger);
const publication = finalizePublication(
  build.distDir,
  build.manifest,
  audit.canonicalBatch.manuscripts,
  ledgerResult.decisions,
);
saveLedger(ledgerPath, ledger);

const report = audit.report;
report.decisions = ledgerResult.decisions;
report.publishedCount = publication.verdict.publishedCount;
report.returnedCount = publication.verdict.returnedCount;
report.compliantReturned = publication.verdict.compliantReturned;
report.falseReturnRate = publication.verdict.falseReturnRate;
report.decisionDigest = publication.verdict.decisionDigest;
report.decision = publication.verdict.decision;
report.artifactAudit = publication.artifactAudit;
report.runMetadata.newlyPublishedCount = ledgerResult.newlyPublishedCount;
report.runMetadata.duplicateSuppressedCount =
  audit.canonicalBatch.duplicateCount + ledgerResult.duplicateSuppressedCount;
report.recordCap.totalFindings = report.decisions.reduce(
  (total, decision) => total + decision.findings.length,
  0,
);
report.recordCap.capReached =
  report.recordCap.capReached || report.decisions.some((decision) => decision.findingsTruncated > 0);

mkdirSync(join(rootDir, "artifacts"), { recursive: true });
writeFileSync(
  join(rootDir, "artifacts", "publish-report.json"),
  `${stableStringify(report)}\n`,
  "utf8",
);

console.log(
  JSON.stringify({
    buildId: report.buildId,
    decision: report.decision,
    published: report.publishedCount,
    returned: report.returnedCount,
    newlyPublished: report.runMetadata.newlyPublishedCount,
    duplicateSuppressed: report.runMetadata.duplicateSuppressedCount,
    falseReturnRate: report.falseReturnRate,
    wallRatio: report.runMetadata.wallRatio,
    peakBrowserRssMiB: report.runMetadata.peakBrowserRssMiB,
    debugMaps: report.artifactAudit.debugMapCount,
  }),
);

if (
  report.decision !== "publish" ||
  report.artifactAudit.debugMapCount > 0 ||
  report.artifactAudit.sourcePathLeakCount > 0 ||
  report.runMetadata.peakBrowserRssMiB > report.runMetadata.maxBrowserRssMiB ||
  report.runMetadata.wallRatio > 2 ||
  report.falseReturnRate > 0.02
) {
  process.exitCode = 1;
}
