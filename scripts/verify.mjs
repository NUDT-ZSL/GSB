import { spawnSync } from "node:child_process";
import { promises as fs } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const startedAt = Date.now();
const steps = [
  { id: "typecheck", command: "npm", args: ["run", "typecheck"] },
  { id: "unit-tests", command: "npm", args: ["test"] },
  { id: "build", command: "npm", args: ["run", "build"] },
  { id: "browser-audit", command: "node", args: ["scripts/audit.mjs"] },
  { id: "report", command: "node", args: ["scripts/report.mjs"] },
];

const stepTimings = [];
let failedStep = null;

for (const step of steps) {
  const stepStarted = Date.now();
  console.log(`\n[verify] === ${step.id} ===`);
  const result = spawnSync(step.command, step.args, {
    cwd: ROOT,
    stdio: "inherit",
    env: process.env,
    shell: process.platform === "win32",
  });
  const durationMs = Date.now() - stepStarted;
  stepTimings.push({ id: step.id, durationMs, exitCode: result.status ?? result.signal ?? 1 });
  if (result.status !== 0) {
    failedStep = step.id;
    break;
  }
}

const totalDurationMs = Date.now() - startedAt;
const timing = {
  schemaVersion: 1,
  startedAt: new Date(startedAt).toISOString(),
  endedAt: new Date().toISOString(),
  totalDurationMs,
  totalDurationSeconds: Number((totalDurationMs / 1000).toFixed(2)),
  limitMs: 600000,
  withinTenMinutes: totalDurationMs <= 600000,
  steps: stepTimings,
  failedStep,
};
await fs.mkdir(path.join(ROOT, "artifacts"), { recursive: true });
await fs.writeFile(path.join(ROOT, "artifacts", "verification-pipeline.json"), JSON.stringify(timing, null, 2) + "\n");
console.log(`\n[verify] total ${timing.totalDurationSeconds}s; failedStep=${failedStep ?? "none"}`);
if (failedStep) process.exit(1);

const verdictPath = path.join(ROOT, "artifacts", "verification", "release-verdict.json");
try {
  const verdict = JSON.parse(await fs.readFile(verdictPath, "utf8"));
  if (verdict.decision !== "GO") {
    console.error(`[verify] release verdict ${verdict.decision}; blocking checks: ${verdict.blockingFailures.length}`);
    process.exit(2);
  }
  console.log("[verify] release verdict GO");
} catch (error) {
  console.error("[verify] unable to read release verdict", error);
  process.exit(1);
}
