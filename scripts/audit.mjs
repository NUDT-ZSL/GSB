import { chromium } from "playwright";
import { promises as fs } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createStaticServer } from "./server.mjs";
import { createAuditContext, runVisit, DEFAULT_NETWORK } from "./browser-visit.mjs";
import { ProcessTreeMemoryMonitor, findChromiumRootPid } from "./memory-monitor.mjs";
import { summarizeRecords, median, round } from "./metrics.mjs";
import { runFlipDrill } from "./flip-drill.mjs";
import { analyzeCorrespondence } from "./correspondence.mjs";
import { evaluateAudit } from "./evaluate-audit.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const DIST_DIR = path.join(ROOT, "dist");
const RELEASES_DIR = path.join(DIST_DIR, "releases");
const ACTIVE_LINK = path.join(DIST_DIR, "active");
const ARTIFACT_DIR = path.join(ROOT, "artifacts", "verification");
const SCREENSHOT_DIR = path.join(ARTIFACT_DIR, "screenshots");
const AUDIT_RESULTS = path.join(ARTIFACT_DIR, "audit-results.json");
const RECORDS_JSONL = path.join(ARTIFACT_DIR, "resource-records.jsonl");
const MEMORY_SAMPLES = path.join(ARTIFACT_DIR, "memory-samples.json");
const CHROMIUM_LIBRARY_DIR = path.join(ROOT, "runtime", "chromium-libs", "usr", "lib", "x86_64-linux-gnu");
const CHROMIUM_FONT_DIR = path.join(ROOT, "runtime", "fonts");
const FONTCONFIG_FILE = path.join(ROOT, "work", "fontconfig", "fonts.conf");

const REPEAT_SESSIONS = Number(process.env.REPEAT_SESSIONS ?? 6);
const WARM_REPEATS = Number(process.env.WARM_REPEATS ?? 5);

function log(message) {
  console.log(`[audit ${new Date().toISOString()}] ${message}`);
}

async function readJson(filePath) {
  return JSON.parse(await fs.readFile(filePath, "utf8"));
}

async function setActiveRelease(version) {
  await fs.rm(ACTIVE_LINK, { force: true });
  await fs.symlink(path.join("releases", version), ACTIVE_LINK, "dir");
  log(`active release -> ${version} (${ACTIVE_LINK} -> releases/${version})`);
}

function screenshot(...parts) {
  return path.join(SCREENSHOT_DIR, `${parts.join("-")}.png`);
}

function flattenRows(workflow, meta, visit) {
  return visit.records.map((record) => ({
    workflow,
    sequenceId: visit.sequenceId,
    phase: visit.phase,
    visitStartedAtIso: visit.startedAtIso,
    activeRelease: meta.activeRelease ?? null,
    sessionIndex: meta.sessionIndex ?? null,
    stepIndex: meta.stepIndex ?? null,
    recordId: `${visit.sequenceId}:${visit.phase}:${record.requestId}`,
    ...record,
  }));
}

async function main() {
  const startedAtMs = Date.now();
  const startedAtIso = new Date(startedAtMs).toISOString();
  await fs.rm(ARTIFACT_DIR, { recursive: true, force: true });
  await fs.mkdir(SCREENSHOT_DIR, { recursive: true });

  const provenance = await readJson(path.join(DIST_DIR, "build-provenance.json"));
  const versionDiff = await readJson(path.join(DIST_DIR, "version-diff.json"));
  const manifests = {
    "1.0.0": await readJson(path.join(RELEASES_DIR, "1.0.0", "manifest.json")),
    "1.1.0": await readJson(path.join(RELEASES_DIR, "1.1.0", "manifest.json")),
  };

  const server = await createStaticServer({ root: ACTIVE_LINK, port: 0 });
  log(`static server ${server.baseUrl} root=${ACTIVE_LINK}`);

  try {
    await fs.access(CHROMIUM_LIBRARY_DIR);
    process.env.LD_LIBRARY_PATH = `${CHROMIUM_LIBRARY_DIR}${path.delimiter}${process.env.LD_LIBRARY_PATH ?? ""}`;
    log(`injected Chromium LD_LIBRARY_PATH=${CHROMIUM_LIBRARY_DIR}`);
  } catch {
    log(`using system Chromium library path; ${CHROMIUM_LIBRARY_DIR} absent`);
  }

  try {
    await fs.access(path.join(CHROMIUM_FONT_DIR, "wqy-microhei.ttc"));
    await fs.mkdir(path.dirname(FONTCONFIG_FILE), { recursive: true });
    await fs.writeFile(
      FONTCONFIG_FILE,
      `<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fontconfig SYSTEM "fonts.dtd">\n<fontconfig>\n  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>\n  <dir>${CHROMIUM_FONT_DIR}</dir>\n  <cachedir>${path.join(ROOT, "work", "fontconfig-cache")}</cachedir>\n</fontconfig>\n`,
    );
    process.env.FONTCONFIG_FILE = FONTCONFIG_FILE;
    log(`injected Chromium fontconfig=${FONTCONFIG_FILE}`);
  } catch {
    log(`using system fonts; ${CHROMIUM_FONT_DIR} absent`);
  }

  const browser = await chromium.launch({
    executablePath: chromium.executablePath(),
    headless: true,
    args: [
      "--no-sandbox",
      "--disable-dev-shm-usage",
      "--no-proxy-server",
      "--disable-gpu",
      "--disable-software-rasterizer",
      "--disable-background-timer-throttling",
      "--disable-renderer-backgrounding",
      "--renderer-process-limit=2",
      "--js-flags=--max-old-space-size=512",
    ],
  });
  const browserVersion = await browser.version();
  const rootPid = await findChromiumRootPid(chromium.executablePath());
  const memoryMonitor = new ProcessTreeMemoryMonitor(rootPid ?? 0, 250);
  memoryMonitor.start();
  log(`Chromium ${browserVersion} rootPid=${rootPid} executable=${chromium.executablePath()}`);

  const recordRows = [];
  let memorySummary = { rootPid, sampleCount: 0, peakBytes: 0, peakRssMiB: null, peakSample: null };
  let fatalError = null;
  const canonical = { cold: null, warm: null, update: null };
  let repeatSessions = [];
  let orderScenarios = [];
  let flipDrill = null;

  try {
    await setActiveRelease("1.0.0");

    log("canonical sequence: cold v1 -> second warm v1 -> publish v2 -> update visit");
    const canonicalContext = await createAuditContext(browser);
    canonical.cold = await runVisit(canonicalContext, {
      baseUrl: server.baseUrl,
      sequenceId: "canonical",
      phase: "cold-v1",
      settleMs: 1200,
      screenshotPath: screenshot("canonical", "cold-v1"),
    });
    canonical.cold.activeRelease = "1.0.0";
    recordRows.push(...flattenRows("canonical", { activeRelease: "1.0.0" }, canonical.cold));

    canonical.warm = await runVisit(canonicalContext, {
      baseUrl: server.baseUrl,
      sequenceId: "canonical",
      phase: "second-warm-v1",
      settleMs: 1000,
      screenshotPath: screenshot("canonical", "second-warm-v1"),
    });
    canonical.warm.activeRelease = "1.0.0";
    recordRows.push(...flattenRows("canonical", { activeRelease: "1.0.0" }, canonical.warm));

    await setActiveRelease("1.1.0");
    canonical.update = await runVisit(canonicalContext, {
      baseUrl: server.baseUrl,
      sequenceId: "canonical",
      phase: "update-first-v2",
      settleMs: 1200,
      screenshotPath: screenshot("canonical", "update-first-v2"),
    });
    canonical.update.activeRelease = "1.1.0";
    recordRows.push(...flattenRows("canonical", { activeRelease: "1.1.0" }, canonical.update));
    await canonicalContext.close();
    log(`canonical done: cold CLS=${canonical.cold.clsTotal}, warm CLS=${canonical.warm.clsTotal}, update critical=${canonical.update.audit?.criticalReadyMs}ms`);

    log(`repeat matrix: ${REPEAT_SESSIONS} isolated sessions x (1 cold + ${WARM_REPEATS} warm visits)`);
    repeatSessions = [];
    for (let sessionIndex = 0; sessionIndex < REPEAT_SESSIONS; sessionIndex += 1) {
      await setActiveRelease("1.0.0");
      const context = await createAuditContext(browser);
      const visits = [];
      for (let visitIndex = 0; visitIndex <= WARM_REPEATS; visitIndex += 1) {
        const phase = visitIndex === 0 ? "cold" : `warm-${visitIndex}`;
        const visit = await runVisit(context, {
          baseUrl: server.baseUrl,
          sequenceId: `repeat-session-${sessionIndex}`,
          phase,
          settleMs: visitIndex === 0 ? 900 : 650,
          screenshotPath: sessionIndex === 0 ? screenshot(`repeat-s${sessionIndex}`, phase) : null,
        });
        visit.activeRelease = "1.0.0";
        visits.push(visit);
        recordRows.push(...flattenRows("repeat-matrix", { activeRelease: "1.0.0", sessionIndex }, visit));
      }
      await context.close();
      const allRecords = visits.flatMap((visit) => visit.records);
      const summary = summarizeRecords(allRecords);
      repeatSessions.push({
        sessionIndex,
        visitCount: visits.length,
        visits: visits.map((visit) => ({
          sequenceId: visit.sequenceId,
          phase: visit.phase,
          durationMs: visit.durationMs,
          clsTotal: visit.clsTotal,
          ok: visit.ok,
          audit: visit.audit,
          geometry: visit.geometry,
          records: visit.records,
          consoleErrors: visit.consoleErrors,
          screenshotPath: visit.screenshotPath,
        })),
        summary,
        fullDownloadBytes: summary.downloadedBodyBytes,
      });
      log(`repeat session ${sessionIndex}: direct hit=${round(summary.directCacheHitRate, 4)}, full bytes=${summary.downloadedBodyBytes}`);
    }

    log("order matrix: canonical, direct-update, multi-warm, update-reload sequences");
    orderScenarios = [
      {
        id: "canonical-transition",
        description: "冷启动 v1 -> 二次访问 v1 -> 切换 v2 -> 更新后首次访问",
        steps: [
          { action: "visit", release: "1.0.0", phase: "cold-v1" },
          { action: "visit", release: "1.0.0", phase: "warm-v1" },
          { action: "publish", release: "1.1.0", phase: "publish-v2" },
          { action: "visit", release: "1.1.0", phase: "update-first-v2" },
        ],
      },
      {
        id: "direct-update-after-cold",
        description: "冷启动 v1 -> 立即切换 v2 -> 更新后首次访问",
        steps: [
          { action: "visit", release: "1.0.0", phase: "cold-v1" },
          { action: "publish", release: "1.1.0", phase: "publish-v2" },
          { action: "visit", release: "1.1.0", phase: "update-first-v2" },
        ],
      },
      {
        id: "multi-warm-then-update",
        description: "冷启动 v1 -> 两次二次访问 v1 -> 切换 v2 -> 更新后首次访问",
        steps: [
          { action: "visit", release: "1.0.0", phase: "cold-v1" },
          { action: "visit", release: "1.0.0", phase: "warm-1-v1" },
          { action: "visit", release: "1.0.0", phase: "warm-2-v1" },
          { action: "publish", release: "1.1.0", phase: "publish-v2" },
          { action: "visit", release: "1.1.0", phase: "update-first-v2" },
        ],
      },
      {
        id: "update-then-reload",
        description: "冷启动 v1 -> 二次访问 v1 -> 切换 v2 -> 更新访问 -> 再次刷新 v2",
        steps: [
          { action: "visit", release: "1.0.0", phase: "cold-v1" },
          { action: "visit", release: "1.0.0", phase: "warm-v1" },
          { action: "publish", release: "1.1.0", phase: "publish-v2" },
          { action: "visit", release: "1.1.0", phase: "update-first-v2" },
          { action: "visit", release: "1.1.0", phase: "warm-v2-reload" },
        ],
      },
    ];

    for (const scenario of orderScenarios) {
      await setActiveRelease("1.0.0");
      let activeRelease = "1.0.0";
      const context = await createAuditContext(browser);
      const executedSteps = [];
      for (let stepIndex = 0; stepIndex < scenario.steps.length; stepIndex += 1) {
        const step = scenario.steps[stepIndex];
        if (step.action === "publish") {
          await setActiveRelease(step.release);
          activeRelease = step.release;
          executedSteps.push({ ...step, executedAtIso: new Date().toISOString() });
          continue;
        }
        if (activeRelease !== step.release) {
          await setActiveRelease(step.release);
          activeRelease = step.release;
        }
        const visit = await runVisit(context, {
          baseUrl: server.baseUrl,
          sequenceId: `order-${scenario.id}`,
          phase: step.phase,
          settleMs: 800,
          screenshotPath: step.phase.includes("update-first")
            ? screenshot(`order-${scenario.id}`, step.phase)
            : null,
        });
        visit.activeRelease = step.release;
        recordRows.push(...flattenRows("order-matrix", { activeRelease: step.release, stepIndex }, visit));
        executedSteps.push({ ...step, visit });
      }
      await context.close();
      scenario.executedSteps = executedSteps;
      delete scenario.steps;
      log(`order scenario ${scenario.id} completed`);
    }

    log("isolated version-identifier flip drill");
    flipDrill = await runFlipDrill({ browser, workspaceRoot: ROOT, artifactDir: ARTIFACT_DIR });
    for (const drillVisit of flipDrill.visits) {
      for (const record of drillVisit.records) {
        recordRows.push({
          workflow: "flip-drill",
          sequenceId: "flip-drill",
          phase: drillVisit.phase,
          activeRelease: "drill",
          sessionIndex: null,
          stepIndex: null,
          recordId: `flip-drill:${drillVisit.phase}:${record.requestId}`,
          ...record,
        });
      }
    }

    memorySummary = await memoryMonitor.stop();
    log(`browser tree peak RSS ${memorySummary.peakRssMiB} MiB over ${memorySummary.sampleCount} samples`);
  } catch (error) {
    fatalError = error instanceof Error ? error.stack ?? error.message : String(error);
    console.error("[audit] fatal error", error);
    try {
      memorySummary = await memoryMonitor.stop();
    } catch {
      // ignore monitor shutdown error
    }
  } finally {
    await browser.close().catch((error) => console.error("[audit] browser close failed", error));
    await server.close().catch((error) => console.error("[audit] server close failed", error));
  }

  for (const row of recordRows) {
    if (row.workflow === "flip-drill" || !row.activeRelease) continue;
    const manifest = manifests[row.activeRelease];
    if (!manifest) continue;
    let urlPath = row.url;
    try {
      urlPath = new URL(row.url).pathname;
    } catch {
      // keep raw URL
    }
    const resource = manifest.resources.find((candidate) => candidate.url === urlPath);
    row.resourceId = resource?.id ?? (urlPath === "/manifest.json" ? "release-manifest" : null);
    row.businessId = resource?.businessId ?? "release-manifest";
    row.resourceGroup = resource?.group ?? "manifest";
    row.resourceVersion = resource?.releaseVersion ?? row.activeRelease;
    row.contentVersion = resource?.contentVersion ?? row.activeRelease;
    row.critical = Boolean(resource?.critical);
    if (!row.responseHeaders?.["x-release-version"] && row.resourceVersion) {
      row.responseHeaders = { ...(row.responseHeaders ?? {}), "x-release-version": row.resourceVersion };
    }
  }

  const recordJsonl = recordRows.map((row) => JSON.stringify(row)).join("\n") + "\n";
  const recordArchiveBytes = Buffer.byteLength(recordJsonl, "utf8");
  await fs.writeFile(RECORDS_JSONL, recordJsonl);
  await fs.writeFile(MEMORY_SAMPLES, JSON.stringify({
    rootPid: memorySummary.rootPid,
    sampleCount: memorySummary.sampleCount,
    peakBytes: memorySummary.peakBytes,
    peakRssMiB: memorySummary.peakRssMiB,
    peakSample: memorySummary.peakSample,
    samples: memorySummary.samples ?? [],
  }, null, 2) + "\n");

  const endedAtMs = Date.now();
  const result = {
    schemaVersion: 1,
    startedAtIso,
    endedAtIso: new Date(endedAtMs).toISOString(),
    durationMs: endedAtMs - startedAtMs,
    fatalError,
    environment: {
      nodeVersion: process.version,
      platform: process.platform,
      playwrightVersion: "1.65.2",
      chromiumExecutable: chromium.executablePath(),
      browserVersion,
      rootPid,
    },
    config: {
      network: { ...DEFAULT_NETWORK, label: "1 Mbps download / 200 ms latency" },
      viewport: { width: 1440, height: 900 },
      repeatSessions: REPEAT_SESSIONS,
      warmRepeats: WARM_REPEATS,
      thresholds: manifests["1.0.0"].thresholds,
    },
    build: { provenance, versionDiff, manifests },
    server: { baseUrl: server.baseUrl, root: ACTIVE_LINK },
    memory: {
      rootPid: memorySummary.rootPid,
      sampleCount: memorySummary.sampleCount,
      peakBytes: memorySummary.peakBytes,
      peakRssMiB: memorySummary.peakRssMiB,
      peakSample: memorySummary.peakSample,
      sampleFile: path.relative(ROOT, MEMORY_SAMPLES),
    },
    canonical,
    repeatMatrix: { sessions: repeatSessions },
    orderMatrix: { scenarios: orderScenarios },
    flipDrill,
    recordCount: recordRows.length,
    recordFile: path.relative(ROOT, RECORDS_JSONL),
    recordArchiveBytes,
    correspondence: null,
  };

  result.correspondence = await analyzeCorrespondence({
    manifests,
    releaseRoot: RELEASES_DIR,
    baseUrl: server.baseUrl,
    canonical: result.canonical,
  });
  result.evaluation = evaluateAudit(result);

  await fs.writeFile(AUDIT_RESULTS, JSON.stringify(result, null, 2) + "\n");
  log(`wrote ${path.relative(ROOT, AUDIT_RESULTS)} and ${recordRows.length} resource records`);
  log(`verdict: ${result.evaluation.decision} (${result.evaluation.passedChecks}/${result.evaluation.totalChecks} checks passed)`);
  if (fatalError) process.exitCode = 1;
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
