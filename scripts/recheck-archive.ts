import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { runAudit } from "../src/auditor.js";
import { readArchive } from "../src/archive.js";
import { buildProject } from "../src/build.js";
import { stableStringify } from "../src/canonical.js";
import { baseBatch } from "../src/manuscripts.js";
import type { SessionEvidence } from "../src/types.js";

const rootDir = process.cwd();
const archiveArgument = argumentValue("--archive") ?? join(rootDir, "artifacts", "observations", "latest.json");
const archivePath = resolve(rootDir, archiveArgument);
if (!existsSync(archivePath)) {
  throw new Error(`Archive not found: ${archivePath}`);
}
const COMPARABLE_FIELDS: Array<keyof SessionEvidence> = [
  "configId",
  "viewport",
  "bandwidth",
  "manuscriptId",
  "pageSha256",
  "provenanceMatched",
  "a11yNames",
  "headings",
  "listOutline",
  "expectedListOutline",
  "internalLinks",
  "externalLinks",
  "scriptElements",
  "inlineEventAttributes",
  "javascriptUrls",
  "cspScriptRestricted",
  "scriptExecutionEventCount",
  "externalRequestCount",
  "passed",
];
const archive = readArchive(archivePath);
const build = await buildProject({
  rootDir,
  distDir: join(rootDir, "dist"),
  batch: baseBatch(),
});
if (
  build.manifest.buildId !== archive.buildId ||
  build.manifest.sourceDigest !== archive.sourceDigest
) {
  throw new Error("Current deterministic build does not match the archived build");
}

const replay = await runAudit({
  rootDir,
  distDir: build.distDir,
  archiveDir: join(rootDir, "artifacts", "observations"),
  batch: baseBatch(),
  writeArchive: false,
});

const currentSessions = [...replay.report.sessions].sort(compareSession);
const archivedSessions = [...archive.sessions].sort(compareSession);
const mismatches: Array<{ manuscriptId: string; configId: string; field: string }> = [];
for (let index = 0; index < Math.max(currentSessions.length, archivedSessions.length); index += 1) {
  const current = currentSessions[index];
  const archived = archivedSessions[index];
  if (!current || !archived) {
    mismatches.push({
      manuscriptId: current?.manuscriptId ?? archived?.manuscriptId ?? "unknown",
      configId: current?.configId ?? archived?.configId ?? "unknown",
      field: "session-presence",
    });
    continue;
  }
  for (const field of COMPARABLE_FIELDS) {
    if (stableStringify(current[field]) !== stableStringify(archived[field])) {
      mismatches.push({
        manuscriptId: current.manuscriptId,
        configId: current.configId,
        field,
      });
    }
  }
}

const result = {
  schemaVersion: "1",
  archivedBuildId: archive.buildId,
  rebuiltBuildId: build.manifest.buildId,
  servedFrom: archive.servedFrom,
  archivedSessionCount: archivedSessions.length,
  replayedSessionCount: currentSessions.length,
  matched: mismatches.length === 0,
  mismatches,
  replayedAt: new Date().toISOString(),
};
mkdirSync(join(rootDir, "artifacts"), { recursive: true });
writeFileSync(
  join(rootDir, "artifacts", "recheck-report.json"),
  `${stableStringify(result)}\n`,
  "utf8",
);
console.log(JSON.stringify(result));
if (!result.matched) {
  process.exitCode = 1;
}

function compareSession(left: SessionEvidence, right: SessionEvidence): number {
  return `${left.configId}:${left.manuscriptId}`.localeCompare(
    `${right.configId}:${right.manuscriptId}`,
  );
}

function argumentValue(name: string): string | undefined {
  const index = process.argv.indexOf(name);
  return index >= 0 ? process.argv[index + 1] : undefined;
}
