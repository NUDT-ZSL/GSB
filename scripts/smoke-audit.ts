import { resolve } from "node:path";
import { startArchiveServer } from "../src/server/archive-server.js";
import { launchChromium } from "../src/core/browser.js";
import { auditRound, setAuditCorpus } from "../src/core/browser-audit.js";
import { MATRIX_PROFILES, type CorpusFile } from "../src/core/corpus.js";
import { ensureDir, pathFromRoot, readJson } from "../src/util.js";

const corpus = readJson<CorpusFile>(pathFromRoot("data/corpus.json"));
setAuditCorpus(corpus.fragments.filter((fragment) => fragment.batchId === "BATCH-GSB-01"));
ensureDir(pathFromRoot("artifacts/screenshots-smoke"));

const server = await startArchiveServer();
const launched = await launchChromium();
try {
  const profile = { ...MATRIX_PROFILES[0]!, id: "smoke-batch-01" };
  console.log("smoke start", server.baseUrl, launched.version);
  const outcome = await auditRound({
    baseUrl: server.baseUrl,
    browser: launched.browser,
    profile,
    screenshotDir: resolve(pathFromRoot("artifacts"), "screenshots-smoke"),
    batchId: "BATCH-GSB-01",
    rootPid: launched.rootPid,
  });
  console.log("smoke result", JSON.stringify({
    pass: outcome.result.pass,
    failures: outcome.result.failures,
    rendered: outcome.result.renderedFragmentCount,
    fields: `${outcome.result.fieldChecks.passed}/${outcome.result.fieldChecks.total}`,
    clicks: outcome.result.clicks,
    external: outcome.result.requests.externalHostCount,
    catalog: outcome.result.requests.catalogCount,
    memory: outcome.result.memory,
    scripts: outcome.result.scripts,
    canaries: outcome.result.canaries,
    requestCount: outcome.requests.length,
    topicDocumentRequests: outcome.requests.filter((request) => request.url.includes("/?round=smoke-batch-01")).length,
    catalogRequests: outcome.requests.filter((request) => request.url.includes("/catalog/sheets/")).length,
  }, null, 2));
  console.log("clicks", outcome.clicks.map((click) => ({ id: click.fragmentId, ok: click.ok, ms: click.durationMs, path: click.landedPath, req: click.catalogRequestCount, error: click.error })));
} finally {
  await launched.browser.close();
  await server.close();
}
