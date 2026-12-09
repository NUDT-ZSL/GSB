import { spawnSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const BIN = resolve(ROOT, "node_modules/.bin");

interface Phase {
  name: string;
  ms: number;
  status: number | null;
}

const phases: Phase[] = [];
const startedAt = Date.now();

function run(name: string, bin: string, args: string[]): void {
  const started = Date.now();
  const result = spawnSync(resolve(BIN, bin), args, { cwd: ROOT, stdio: "inherit", env: process.env });
  phases.push({ name, ms: Date.now() - started, status: result.status });
  if (result.status !== 0) {
    writeFileSync(
      resolve(ROOT, "artifacts/run-metrics.json"),
      JSON.stringify({ startedAt: new Date(startedAt).toISOString(), totalVerifyMs: Date.now() - startedAt, phases, failedPhase: name }, null, 2),
      "utf8",
    );
    console.error(`[verify] 阶段失败：${name}（status=${result.status}）`);
    process.exit(result.status ?? 1);
  }
}

run("typecheck", "tsc", ["--noEmit"]);
run("media-generate", "tsx", ["scripts/gen-media.ts"]);
run("corpus-generate", "tsx", ["scripts/gen-corpus.ts"]);
run("judge-parity", "tsx", ["scripts/parity-check.ts"]);
run("build", "tsx", ["scripts/build.ts"]);
run("browser-audit", "tsx", ["scripts/audit.ts"]);

const beforeReport = Date.now() - startedAt;
writeFileSync(
  resolve(ROOT, "artifacts/run-metrics.json"),
  JSON.stringify({ startedAt: new Date(startedAt).toISOString(), totalVerifyMs: beforeReport, phases, reportPending: true }, null, 2),
  "utf8",
);

run("finalize-report", "tsx", ["scripts/finalize-report.ts"]);

const total = Date.now() - startedAt;
writeFileSync(
  resolve(ROOT, "artifacts/run-metrics.json"),
  JSON.stringify({ startedAt: new Date(startedAt).toISOString(), finishedAt: new Date().toISOString(), totalVerifyMs: total, phases }, null, 2),
  "utf8",
);
console.log(`[verify] 全流程完成，总耗时 ${(total / 1000).toFixed(1)}s，阶段：${phases.map((p) => `${p.name}=${(p.ms / 1000).toFixed(1)}s`).join(", ")}`);
