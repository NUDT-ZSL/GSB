import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { execSync } from "node:child_process";

const root = process.cwd();
const profile = process.env.BUILD_PROFILE === "legacy" ? "legacy" : "current";
const dataManifest = JSON.parse(fs.readFileSync(path.join(root, "public/data/data-manifest.json"), "utf8"));
const resourceManifest = JSON.parse(fs.readFileSync(path.join(root, "public/resources/resource-manifest.json"), "utf8"));

function sha256Text(text) {
  return crypto.createHash("sha256").update(text).digest("hex");
}

function fingerprintDirectory(directory, extensions) {
  const parts = [];
  const walk = (current) => {
    for (const entry of fs.readdirSync(current, { withFileTypes: true })) {
      const full = path.join(current, entry.name);
      if (entry.isDirectory()) walk(full);
      else if (extensions.some((ext) => entry.name.endsWith(ext))) {
        parts.push(`${path.relative(root, full)}:${sha256Text(fs.readFileSync(full))}`);
      }
    }
  };
  if (fs.existsSync(directory)) walk(directory);
  return sha256Text(parts.sort().join("\n")).slice(0, 16);
}

let gitHead = "unknown";
try {
  gitHead = execSync("git rev-parse HEAD", { cwd: root, encoding: "utf8" }).trim();
} catch {
  gitHead = "uncommitted-recheck";
}

const now = new Date();
const stamp = now.toISOString().replace(/[-:T.Z]/g, "").slice(0, 14);
const buildId = `gsb-recheck-${profile}-${stamp}-${dataManifest.dataFingerprint.slice(0, 8)}`;
const sourceFingerprint = fingerprintDirectory(path.join(root, "src"), [".ts", ".css"]) +
  fingerprintDirectory(path.join(root, "scripts"), [".mjs", ".py"]) +
  sha256Text(fs.readFileSync(path.join(root, "index.html"), "utf8")).slice(0, 16);

const buildInfo = {
  schema: "gsb-braille-build-info/v2",
  buildId,
  profile,
  builtAt: now.toISOString(),
  sourceCommit: gitHead,
  worktreeFingerprint: sourceFingerprint,
  dataRevision: dataManifest.revision,
  dataFingerprint: dataManifest.dataFingerprint,
  resourceFingerprint: sha256Text(JSON.stringify(resourceManifest.criticalResources)),
  scales: dataManifest.scales,
  criticalResourceBytes: resourceManifest.criticalResourceBytes,
  criticalResources: resourceManifest.criticalResources,
  legacyPreloadBytes: resourceManifest.legacyPreloadBytes,
};
fs.writeFileSync(path.join(root, "public/build-info.json"), `${JSON.stringify(buildInfo, null, 2)}\n`, "utf8");
fs.mkdirSync(path.join(root, "../artifacts/recheck"), { recursive: true });
fs.writeFileSync(path.join(root, "../artifacts/recheck/build-info.generated.json"), `${JSON.stringify(buildInfo, null, 2)}\n`, "utf8");
console.log(`[build-info] ${buildId} profile=${profile} data=${dataManifest.dataFingerprint.slice(0, 12)}`);
