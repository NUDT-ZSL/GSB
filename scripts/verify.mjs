import { createHash } from "node:crypto";
import { access, copyFile, mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { createStaticServer } from "./serve.mjs";

const root = resolve(import.meta.dirname, "..");
const dist = join(root, "dist");
const evidence = join(dist, "evidence");
const MAX_ARCHIVED_FRAGMENTS = 96;
const MAX_EVIDENCE_PER_FRAGMENT = 12;
const INTERACTION_THRESHOLD = 0.98;
const FIRST_READABLE_LIMIT_MS = 2500;
const PROCESSING_P95_LIMIT_MS = 120;

const localLibPath = join(root, ".tools/browser-libs/root/usr/lib/x86_64-linux-gnu");
if (await access(localLibPath).then(() => true, () => false)) {
  process.env.LD_LIBRARY_PATH = [localLibPath, process.env.LD_LIBRARY_PATH]
    .filter(Boolean)
    .join(":");
}

const { chromium } = await import("playwright");
const [corpus, contract, buildMetadata, artifactManifest] = await Promise.all([
  readFile(join(root, "data/corpus.json"), "utf8").then(JSON.parse),
  readFile(join(root, "data/site-contract.json"), "utf8").then(JSON.parse),
  readFile(join(evidence, "build.json"), "utf8").then(JSON.parse),
  readFile(join(evidence, "artifact-manifest.json"), "utf8").then(JSON.parse)
]);

const sourceCorpusHash = createHash("sha256")
  .update(await readFile(join(root, "data/corpus.json")))
  .digest("hex");
const sourceContractHash = createHash("sha256")
  .update(await readFile(join(root, "data/site-contract.json")))
  .digest("hex");
if (sourceCorpusHash !== buildMetadata.corpus.sha256 || sourceContractHash !== buildMetadata.contract.sha256) {
  throw new Error("Corpus or contract does not match the finalized build");
}

const server = await createStaticServer(dist, 0);
const browser = await chromium.launch({ headless: true });
const report = {
  schemaVersion: "1.0",
  reportId: `audit-${buildMetadata.buildId.slice(0, 12)}`,
  generatedAt: new Date().toISOString(),
  buildId: buildMetadata.buildId,
  corpusId: corpus.corpusId,
  contractVersion: contract.version,
  browser: { engine: "Chromium", version: browser.version() },
  totals: null,
  checks: null,
  baseline: null,
  verdicts: [],
  archive: null,
  artifactManifest: {
    buildPath: artifactManifest.buildPath,
    reportPath: artifactManifest.reportPath,
    labPath: artifactManifest.labPath,
    publicPaths: artifactManifest.publicPaths,
    internalPaths: artifactManifest.internalPaths
  }
};

function interactionChecks(reference, candidate) {
  return {
    identificationKey:
      reference.identificationKey.itemCount === candidate.identificationKey.itemCount &&
      reference.identificationKey.text === candidate.identificationKey.text,
    legendScroll:
      reference.legendScroll.index === candidate.legendScroll.index &&
      reference.legendScroll.scrollTop === candidate.legendScroll.scrollTop &&
      reference.legendScroll.activeIndex === candidate.legendScroll.activeIndex,
    offlineMaterial:
      reference.offlineMaterial.href === candidate.offlineMaterial.href &&
      reference.offlineMaterial.resolvedPath === candidate.offlineMaterial.resolvedPath,
    speciesSearch:
      reference.speciesSearch.query === candidate.speciesSearch.query &&
      reference.speciesSearch.result === candidate.speciesSearch.result &&
      reference.speciesSearch.resultCount === candidate.speciesSearch.resultCount
  };
}

function objectReadingsEqual(reference, candidate) {
  if (reference.length !== candidate.length) return false;
  return reference.every((left, index) => {
    const right = candidate[index];
    return (
      left.name === right.name &&
      left.expectedType === right.expectedType &&
      left.actualType === right.actualType &&
      left.tagName === right.tagName &&
      left.siteObject === right.siteObject &&
      left.valueSignature === right.valueSignature &&
      right.ownership === "site"
    );
  });
}

function readingMatchesBaseline(reading, baseline) {
  return (
    reading.expectedType === baseline.expectedType &&
    reading.actualType === baseline.actualType &&
    reading.tagName === baseline.tagName &&
    reading.siteObject === baseline.siteObject &&
    reading.valueSignature === baseline.valueSignature &&
    reading.ownership === "site"
  );
}

async function openApplication(page, query = "") {
  await page.goto(`${server.url}/${query}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => document.documentElement.dataset.ready === "true", null, { timeout: 15000 });
  return page.evaluate(() => window.__SITE_STATE__);
}

async function runInteractionProbe(page) {
  return page.evaluate(() => window.__runInteractionProbe__());
}

async function verifyOfflineDownload(page) {
  const downloadPromise = page.waitForEvent("download", { timeout: 6000 });
  await page.click("#offlineMaterialEntry");
  const download = await downloadPromise;
  const failure = await download.failure();
  return {
    filename: download.suggestedFilename(),
    failure,
    passed: failure === null && download.suggestedFilename() === "species-field-guide.txt"
  };
}

function percentile(sorted, ratio) {
  if (sorted.length === 0) return 0;
  return sorted[Math.min(sorted.length - 1, Math.ceil(ratio * sorted.length) - 1)];
}

const profiles = [
  {
    id: "broadband",
    label: "门店宽带",
    latencyMs: 25,
    throughputKbps: 8000,
    viewport: { width: 1366, height: 768 },
    screenshot: join(evidence, "screenshots/broadband.png")
  },
  {
    id: "mobile-weak",
    label: "移动弱网",
    latencyMs: 220,
    throughputKbps: 1200,
    viewport: { width: 390, height: 844 },
    screenshot: join(evidence, "screenshots/mobile-weak.png")
  }
];

try {
  const labPage = await browser.newPage();
  await labPage.goto(`${server.url}/internal/lab.html`, { waitUntil: "domcontentloaded" });
  await labPage.waitForFunction(() => window.__labReady__ === true, null, { timeout: 10000 });
  const labBaseline = await labPage.evaluate(() => window.__readLabBaseline__());

  const appPage = await browser.newPage({ acceptDownloads: true });
  const baselineState = await openApplication(appPage, "?mode=baseline");
  const baselineInteractions = await runInteractionProbe(appPage);
  const baselineDownload = await verifyOfflineDownload(appPage);
  if (!baselineDownload.passed) throw new Error("Baseline offline download did not resolve");

  const batchState = await openApplication(appPage);
  const batchInteractions = await runInteractionProbe(appPage);
  const batchChecks = interactionChecks(baselineInteractions, batchInteractions);
  const batchMatched = Object.values(batchChecks).filter(Boolean).length;
  const clobberedInteractionCount = 4 - batchMatched;
  const batchObjectsMatch = objectReadingsEqual(baselineState.objectReadings, batchState.objectReadings);
  const batchDownload = await verifyOfflineDownload(appPage);

  const analysesByFragment = new Map(baselineState.analyses.map((analysis) => [analysis.fragmentId, analysis]));
  const verdicts = [];
  let rawAttributionConsistent = true;
  let falsePositiveRejections = 0;

  for (let index = 0; index < corpus.fragments.length && index < MAX_ARCHIVED_FRAGMENTS; index += 1) {
    const fragment = corpus.fragments[index];
    const analysis = analysesByFragment.get(fragment.id);
    const rawProbe = await labPage.evaluate((html) => window.__probeRawFragment__(html), fragment.html);
    const baselineByName = new Map(labBaseline.map((reading) => [reading.name, reading]));
    const predictedTargets = new Set(analysis.evidence.map((item) => item.value));
    const perReading = rawProbe.objectReadings.map((reading) => {
      const predictedOwnership = predictedTargets.has(reading.name) ? "fragment" : "site";
      const matchesPrediction = reading.ownership === predictedOwnership;
      rawAttributionConsistent &&= matchesPrediction;
      if (analysis.finalStatus !== "rejected") {
        rawAttributionConsistent &&= readingMatchesBaseline(reading, baselineByName.get(reading.name));
      }
      return { predictedOwnership, matchesPrediction };
    });
    const targetReadings = rawProbe.objectReadings.filter((reading) => predictedTargets.has(reading.name));
    const observedOwnership =
      targetReadings.length === 0
        ? "site"
        : targetReadings.every((reading) => reading.ownership === "fragment")
          ? "fragment"
          : targetReadings.some((reading) => reading.ownership === "fragment")
            ? "mixed"
            : "site";
    const matchesPrediction = perReading.every((item) => item.matchesPrediction);
    if (analysis.finalStatus === "rejected" && observedOwnership === "site") {
      falsePositiveRejections += 1;
    }

    let interactionProbe = { checked: 0, matched: 0, preserved: true };
    if (analysis.finalStatus !== "rejected") {
      const state = await openApplication(appPage, `?fragment=${encodeURIComponent(fragment.id)}`);
      const objectsMatch = objectReadingsEqual(baselineState.objectReadings, state.objectReadings);
      const candidateInteractions = await runInteractionProbe(appPage);
      const checks = interactionChecks(baselineInteractions, candidateInteractions);
      const matched = Object.values(checks).filter(Boolean).length + (objectsMatch ? 0 : -4);
      const boundedMatched = Math.max(0, matched);
      interactionProbe = { checked: 4, matched: boundedMatched, preserved: boundedMatched === 4 };
    }

    verdicts.push({
      fragmentId: fragment.id,
      title: fragment.title,
      source: fragment.source,
      finalStatus: analysis.finalStatus,
      verdict: analysis.verdict,
      collisionCategories: analysis.collisionCategories,
      evidence: analysis.evidence,
      inertSameName: analysis.inertSameName,
      caseOnlyVariants: analysis.caseOnlyVariants,
      sanitizer: analysis.sanitizer,
      locator: `/evidence/session-report.json#/verdicts/${index}`,
      rawAttribution: {
        readings: rawProbe.objectReadings,
        predictedOwnership: predictedTargets.size > 0 ? "fragment" : "site",
        observedOwnership,
        matchesPrediction
      },
      interactionProbe
    });
  }

  const benchmarkPage = await browser.newPage();
  await openApplication(benchmarkPage, "?mode=baseline");
  const latency = await benchmarkPage.evaluate(() => window.__benchmarkFragmentAnalysis__(300));
  latency.p50Ms = Math.round(latency.p50Ms * 100) / 100;
  latency.p95Ms = Math.round(latency.p95Ms * 100) / 100;
  latency.maxMs = Math.round(latency.maxMs * 100) / 100;
  const latencyPassed = latency.sampleCount === 300 && latency.p95Ms <= PROCESSING_P95_LIMIT_MS;

  const networkProfiles = [];
  await mkdir(dirname(profiles[0].screenshot), { recursive: true });
  for (const profile of profiles) {
    const context = await browser.newContext({
      viewport: profile.viewport,
      acceptDownloads: true,
      serviceWorkers: "block"
    });
    const page = await context.newPage();
    const cdp = await context.newCDPSession(page);
    await cdp.send("Network.enable");
    await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
    await cdp.send("Network.emulateNetworkConditions", {
      offline: false,
      latency: profile.latencyMs,
      downloadThroughput: Math.round((profile.throughputKbps * 1024) / 8),
      uploadThroughput: Math.round((profile.throughputKbps * 1024) / 8 / 3),
      connectionType: profile.id === "mobile-weak" ? "cellular3g" : "wifi"
    });
    await page.goto(`${server.url}/?profile=${profile.id}`, { waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => document.documentElement.dataset.ready === "true", null, { timeout: 15000 });
    const metrics = await page.evaluate(() => {
      const visible = Array.from(document.querySelectorAll(".species-entry")).filter((entry) => {
        const rect = entry.getBoundingClientRect();
        return rect.top >= 0 && rect.bottom <= window.innerHeight && rect.left >= 0 && rect.right <= window.innerWidth && rect.width > 0;
      }).length;
      return {
        firstReadableMs: window.__FIRST_READABLE_MS__ ?? performance.now(),
        visibleSpeciesEntries: visible
      };
    });
    await page.screenshot({ path: profile.screenshot, fullPage: false });
    networkProfiles.push({
      id: profile.id,
      label: profile.label,
      latencyMs: profile.latencyMs,
      throughputKbps: profile.throughputKbps,
      firstReadableMs: Math.round(metrics.firstReadableMs * 10) / 10,
      visibleSpeciesEntries: metrics.visibleSpeciesEntries,
      passed:
        metrics.firstReadableMs <= FIRST_READABLE_LIMIT_MS &&
        metrics.visibleSpeciesEntries >= 8
    });
    await context.close();
  }

  const total = corpus.fragments.length;
  const accepted = batchState.accepted;
  const downgraded = batchState.downgraded;
  const rejected = batchState.rejected;
  const partitionBalanced = accepted + downgraded + rejected === total;
  const interactionTotal = verdicts
    .filter((verdict) => verdict.finalStatus !== "rejected")
    .reduce((sum, verdict) => sum + verdict.interactionProbe.checked, 0);
  const interactionMatched = verdicts
    .filter((verdict) => verdict.finalStatus !== "rejected")
    .reduce((sum, verdict) => sum + verdict.interactionProbe.matched, 0);
  const interactionRate = interactionTotal === 0 ? 0 : interactionMatched / interactionTotal;
  const networkPassed = networkProfiles.every((profile) => profile.passed);
  const maliciousBatchClean =
    batchObjectsMatch &&
    clobberedInteractionCount === 0 &&
    batchDownload.passed &&
    rawAttributionConsistent;
  const allChecksPassed =
    partitionBalanced &&
    rawAttributionConsistent &&
    maliciousBatchClean &&
    interactionRate >= INTERACTION_THRESHOLD &&
    networkPassed &&
    latencyPassed &&
    falsePositiveRejections <= 2;

  report.totals = {
    total,
    accepted,
    downgraded,
    rejected,
    collisionFragments: verdicts.filter((verdict) => verdict.verdict === "collision").length,
    falsePositiveRejections
  };
  report.checks = {
    rawAttributionConsistent,
    partitionBalanced,
    maliciousBatchClean,
    clobberedInteractionCount,
    interactionRetention: {
      matched: interactionMatched,
      total: interactionTotal,
      rate: Math.round(interactionRate * 10000) / 10000,
      threshold: INTERACTION_THRESHOLD,
      passed: interactionRate >= INTERACTION_THRESHOLD
    },
    networkProfiles,
    processingLatency: {
      sampleCount: latency.sampleCount,
      p50Ms: latency.p50Ms,
      p95Ms: latency.p95Ms,
      maxMs: latency.maxMs,
      thresholdMs: PROCESSING_P95_LIMIT_MS,
      passed: latencyPassed
    },
    passed: allChecksPassed
  };
  report.baseline = {
    objectReadings: baselineState.objectReadings,
    interactions: baselineInteractions
  };
  report.verdicts = verdicts;
  report.archive = {
    policy: "单文件覆盖式留档；片段明细最多 96 条、每片段证据最多 12 条，不保留历史轮次。",
    archivedFragments: verdicts.length,
    maxArchivedFragments: MAX_ARCHIVED_FRAGMENTS,
    maxEvidencePerFragment: MAX_EVIDENCE_PER_FRAGMENT,
    historyRetained: 0
  };

  const tempReport = join(evidence, "session-report.tmp.json");
  await writeFile(tempReport, `${JSON.stringify(report, null, 2)}\n`);
  await rename(tempReport, join(evidence, "session-report.json"));
  await mkdir(join(root, "artifacts"), { recursive: true });
  await copyFile(join(evidence, "session-report.json"), join(root, "artifacts/browser-audit-report.json"));

  console.log(JSON.stringify({
    buildId: report.buildId,
    totals: report.totals,
    rawAttributionConsistent,
    clobberedInteractionCount,
    interactionRetention: report.checks.interactionRetention,
    networkProfiles,
    processingLatency: report.checks.processingLatency,
    passed: allChecksPassed
  }, null, 2));

  if (!allChecksPassed) process.exitCode = 1;
} finally {
  await browser.close();
  await server.close();
}
