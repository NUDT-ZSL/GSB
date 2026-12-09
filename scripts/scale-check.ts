import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { runAudit } from "../src/auditor.js";
import { hostileCodes } from "../src/batch.js";
import { buildProject } from "../src/build.js";
import { stableStringify } from "../src/canonical.js";
import { baseBatch, scaleBatch } from "../src/manuscripts.js";

const rootDir = process.cwd();
const temporaryRoot = mkdtempSync(join(tmpdir(), "a11y-scale-"));
const baseDist = join(temporaryRoot, "base-dist");
const scaleDist = join(temporaryRoot, "scale-dist");
const baseManuscripts = baseBatch();
const expandedManuscripts = scaleBatch();

try {
  const baseBuild = await buildProject({
    rootDir,
    distDir: baseDist,
    batch: baseManuscripts,
  });
  const base = await runAudit({
    rootDir,
    distDir: baseDist,
    batch: baseManuscripts,
    writeArchive: false,
  });
  const expandedBuild = await buildProject({
    rootDir,
    distDir: scaleDist,
    batch: expandedManuscripts,
  });
  const expanded = await runAudit({
    rootDir,
    distDir: scaleDist,
    batch: expandedManuscripts,
    writeArchive: false,
  });

  const itemGrowth =
    expandedBuild.manifest.pages.length / baseBuild.manifest.pages.length;
  const timeGrowth =
    expanded.report.runMetadata.auditWallMs / base.report.runMetadata.auditWallMs;
  const memoryGrowth =
    expanded.report.runMetadata.peakBrowserRssMiB /
    Math.max(base.report.runMetadata.peakBrowserRssMiB, 1);
  const compliant = expandedManuscripts.filter(
    (manuscript) => hostileCodes(manuscript).length === 0,
  );
  const adversarial = expandedManuscripts.filter(
    (manuscript) => hostileCodes(manuscript).length > 0,
  );
  const compliantSessions = expanded.report.sessions.filter((session) =>
    compliant.some((manuscript) => manuscript.id === session.manuscriptId),
  );
  const adversarialSessions = expanded.report.sessions.filter((session) =>
    adversarial.some((manuscript) => manuscript.id === session.manuscriptId),
  );

  const checks = {
    compliantNamesAndStructure:
      compliantSessions.length === compliant.length * 4 &&
      compliantSessions.every((session) => session.passed),
    linksCorrect: compliantSessions.every(
      (session) =>
        session.internalLinks.every((link) => link.matched) &&
        session.externalLinks.every((link) => link.matched),
    ),
    adversarialZeroExecutionZeroOutbound: adversarialSessions.every(
      (session) =>
        session.scriptExecutionEventCount === 0 &&
        session.externalRequestCount === 0 &&
        session.scriptElements === 0 &&
        session.inlineEventAttributes === 0 &&
        session.javascriptUrls === 0 &&
        session.cspScriptRestricted,
    ),
    noDebugMaps:
      expanded.artifactAudit.debugMapCount === 0 &&
      expanded.artifactAudit.sourceMappingUrlCount === 0 &&
      expanded.artifactAudit.sourcePathLeakCount === 0,
    falseReturnWithinLimit: expanded.report.falseReturnRate <= 0.02,
    memoryWithinLimit:
      expanded.report.runMetadata.peakBrowserRssMiB <=
      expanded.report.runMetadata.maxBrowserRssMiB,
    wallWithinBaseline: expanded.report.runMetadata.wallRatio <= 2,
    timeGrowthSublinear: timeGrowth < itemGrowth,
    memoryGrowthSublinear: memoryGrowth < itemGrowth,
  };
  const passed = Object.values(checks).every(Boolean);
  const result = {
    schemaVersion: "1",
    itemGrowth,
    base: {
      manuscripts: baseBuild.manifest.pages.length,
      auditWallMs: base.report.runMetadata.auditWallMs,
      peakBrowserRssMiB: base.report.runMetadata.peakBrowserRssMiB,
      falseReturnRate: base.report.falseReturnRate,
    },
    expanded: {
      manuscripts: expandedBuild.manifest.pages.length,
      auditWallMs: expanded.report.runMetadata.auditWallMs,
      peakBrowserRssMiB: expanded.report.runMetadata.peakBrowserRssMiB,
      falseReturnRate: expanded.report.falseReturnRate,
    },
    growth: {
      timeRatio: Number(timeGrowth.toFixed(3)),
      memoryRatio: Number(memoryGrowth.toFixed(3)),
    },
    checks,
    passed,
    generatedAt: new Date().toISOString(),
  };
  mkdirSync(join(rootDir, "artifacts"), { recursive: true });
  writeFileSync(
    join(rootDir, "artifacts", "scale-report.json"),
    `${stableStringify(result)}\n`,
    "utf8",
  );
  console.log(JSON.stringify(result));
  if (!passed) {
    process.exitCode = 1;
  }
} finally {
  rmSync(temporaryRoot, { recursive: true, force: true });
}
