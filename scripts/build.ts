import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { buildProject } from "../src/build.js";
import { stableStringify } from "../src/canonical.js";
import { baseBatch } from "../src/manuscripts.js";

const rootDir = process.cwd();
const result = await buildProject({
  rootDir,
  distDir: join(rootDir, "dist"),
  batch: baseBatch(),
});

mkdirSync(join(rootDir, "artifacts"), { recursive: true });
writeFileSync(
  join(rootDir, "artifacts", "build-summary.json"),
  `${stableStringify({
    schemaVersion: "1",
    buildId: result.manifest.buildId,
    sourceDigest: result.manifest.sourceDigest,
    manuscriptCount: result.manifest.pages.length,
    duplicateCount: result.batch.duplicateCount,
    conflicts: result.batch.conflicts,
    artifactAudit: result.artifactAudit,
    manifestSha256: result.manifestSha256,
    distDir: "dist",
  })}\n`,
  "utf8",
);

console.log(
  JSON.stringify({
    buildId: result.manifest.buildId,
    manuscripts: result.manifest.pages.length,
    artifactAudit: result.artifactAudit,
  }),
);
