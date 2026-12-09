import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { runAudit } from "../src/auditor.js";
import { stableStringify } from "../src/canonical.js";
import { baseBatch } from "../src/manuscripts.js";

const rootDir = process.cwd();
const result = await runAudit({
  rootDir,
  distDir: join(rootDir, "dist"),
  archiveDir: join(rootDir, "artifacts", "observations"),
  batch: baseBatch(),
});

mkdirSync(join(rootDir, "artifacts"), { recursive: true });
writeFileSync(
  join(rootDir, "artifacts", "audit-report.json"),
  `${stableStringify(result.report)}\n`,
  "utf8",
);

console.log(
  JSON.stringify({
    buildId: result.report.buildId,
    decision: result.report.decision,
    published: result.report.publishedCount,
    returned: result.report.returnedCount,
    falseReturnRate: result.report.falseReturnRate,
    wallRatio: result.report.runMetadata.wallRatio,
    peakBrowserRssMiB: result.report.runMetadata.peakBrowserRssMiB,
    archive: result.report.runMetadata.archivePath,
  }),
);

if (
  result.report.decision !== "publish" ||
  result.report.artifactAudit.debugMapCount > 0 ||
  result.report.artifactAudit.sourcePathLeakCount > 0 ||
  result.report.runMetadata.peakBrowserRssMiB > result.report.runMetadata.maxBrowserRssMiB
) {
  process.exitCode = 1;
}
