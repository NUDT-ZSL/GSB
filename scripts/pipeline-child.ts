import { resolve } from "node:path";
import {
  auditCorpus,
  auditPageCompliance,
  falsePositiveRate,
} from "../src/audit-core.js";
import { writeDecisionSurfaces, buildSite } from "../src/build.js";
import { launchChromium } from "../src/browser.js";
import { readCorpusManifest } from "../src/corpus.js";
import { startPeakMemoryMonitor } from "../src/process-memory.js";
import { startStaticServer } from "../src/server.js";
import type { ReferenceDecision } from "../src/types.js";
import {
  readJsonl,
  round,
  sha256,
  writeJson,
} from "../src/util.js";

async function main(): Promise<void> {
  const corpusArg = process.argv.find((arg) => arg.startsWith("--corpus="));
  const corpusId = (corpusArg?.split("=")[1] ?? "baseline") as
    | "baseline"
    | "scale3";
  const outArg = process.argv.find((arg) => arg.startsWith("--out="));
  const outPath =
    outArg?.split("=")[1] ?? `work/perf-${corpusId}.json`;
  const distDir = resolve(process.cwd(), `work/perf/${corpusId}/dist`);
  const manifest = await readCorpusManifest(corpusId);
  const reference = await readJsonl<ReferenceDecision>(
    resolve(process.cwd(), `reference/decisions.${corpusId}.jsonl`),
  );
  const monitor = startPeakMemoryMonitor(80);
  const started = Date.now();
  const buildStarted = Date.now();
  const releaseSalt = sha256("facility-poster-release-v1").slice(0, 12);
  const built = await buildSite(
    {
      distDir,
      fixtureRoot: resolve(process.cwd(), "fixtures"),
      releaseSalt,
    },
    manifest,
  );
  const buildMs = Date.now() - buildStarted;
  const server = await startStaticServer(distDir, 0);
  const launched = await launchChromium();
  try {
    const concurrency =
      manifest.fragments.length <= 64 ? 4 : 20;
    const auditStarted = Date.now();
    const audit = await auditCorpus({
      manifest,
      fixtureRoot: resolve(process.cwd(), "fixtures"),
      distDir,
      baseUrl: server.baseUrl,
      browser: launched.browser,
      concurrency,
      runKind: corpusId === "scale3" ? "scale3" : "ordered",
      probeRaw: false,
      skipPageAudit: true,
      executablePath: launched.executablePath,
      librariesPath: launched.librariesPath,
    });
    const auditMs = Date.now() - auditStarted;
    await writeDecisionSurfaces(
      {
        distDir,
        fixtureRoot: resolve(process.cwd(), "fixtures"),
        decisions: audit.decisions,
        releaseSalt,
      },
      manifest,
    );
    const complianceStarted = Date.now();
    const compliance = await auditPageCompliance({
      browser: launched.browser,
      baseUrl: server.baseUrl,
      distDir,
      concurrency: manifest.fragments.length <= 64 ? 4 : 8,
      scope: "public",
    });
    const complianceMs = Date.now() - complianceStarted;
    const totalMs = Date.now() - started;
    const memory = monitor.stop();
    const falsePositives = falsePositiveRate(audit.decisions, reference);
    const released = audit.decisions.filter(
      (decision) => decision.verdict === "release",
    );
    const result = {
      schemaVersion: 1,
      corpusId,
      fragments: manifest.fragments.length,
      buildMs,
      adjudicateMs: auditMs,
      totalMs,
      nodePeakRssBytes: memory.nodePeakRssBytes,
      treePeakRssBytes: memory.treePeakRssBytes,
      browserPageWorkers: concurrency,
      compliancePageWorkers:
        manifest.fragments.length <= 64 ? 4 : 8,
      phaseMs: {
        ...audit.phaseMs,
        complianceMs,
      },
      decisions: {
        release: released.length,
        reject: audit.decisions.length - released.length,
      },
      metrics: {
        minOutlineConsistency: round(
          Math.min(
            ...released.map((decision) => decision.minOutlineConsistency),
          ),
          4,
        ),
        minLegendConsistency: round(
          Math.min(
            ...released.map((decision) => decision.minLegendConsistency),
          ),
          4,
        ),
        maxModeGeometryDelta: round(
          Math.max(
            ...released.map((decision) => decision.maxModeGeometryDelta),
          ),
          4,
        ),
        legitimateRejected: falsePositives.legitimateRejected,
        legitimateTotal: falsePositives.legitimateTotal,
        falsePositiveRate: round(falsePositives.rate, 6),
      },
      session: compliance.totals,
      complianceExternalUrls: compliance.externalUrls,
      files: built.files.length,
      decisionHash: sha256(
        audit.decisions
          .map((decision) => JSON.stringify(decision))
          .sort()
          .join("\n"),
      ),
    };
    await writeJson(resolve(process.cwd(), outPath), result);
    console.log(JSON.stringify(result));
  } finally {
    await launched.browser.close();
    await server.close();
  }
}

await main();
