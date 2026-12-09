import { chromium } from "playwright";
import { execSync, spawn } from "node:child_process";
import { mkdirSync, readFileSync, readdirSync, writeFileSync, unlinkSync, existsSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const artifactsDir = resolve(root, "artifacts");
const screenshotDir = resolve(artifactsDir, "screenshots");
const logDir = resolve(artifactsDir, "logs");
mkdirSync(screenshotDir, { recursive: true });
mkdirSync(logDir, { recursive: true });
const workTmpDir = resolve(root, "work/tmp");
mkdirSync(workTmpDir, { recursive: true });
process.env.TMPDIR = workTmpDir;

const policy = JSON.parse(readFileSync(resolve(root, "policy/evaluation-policy.json"), "utf8"));
const sequence = JSON.parse(readFileSync(resolve(root, "policy/usage-sequence.json"), "utf8"));
const manifest = JSON.parse(readFileSync(resolve(root, "dist/build-manifest.json"), "utf8"));
const expectedEdits = JSON.parse(readFileSync(resolve(root, "corpus/expected-edits.json"), "utf8"));

const port = policy.port;
const baseUrl = `http://${policy.staticHost}:${port}`;
const requestLogPath = resolve(artifactsDir, "server-requests.jsonl");
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const round = (value, digits = 3) => Number(Number(value).toFixed(digits));

function writeJsonl(path, rows) {
  writeFileSync(path, rows.length ? `${rows.map((row) => JSON.stringify(row)).join("\n")}\n` : "", "utf8");
}

function percentile(values, ratio) {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * ratio) - 1));
  return round(sorted[index], 3);
}

function latencySummary(records, predicate = () => true) {
  const values = records.filter((record) => typeof record.latencyMs === "number" && predicate(record)).map((record) => record.latencyMs);
  const sorted = [...values].sort((a, b) => a - b);
  return {
    interactionSamples: values.length,
    p50Ms: percentile(values, 0.5),
    p95Ms: percentile(values, 0.95),
    p99Ms: percentile(values, 0.99),
    maxMs: values.length ? round(Math.max(...values), 3) : null,
    meanMs: values.length ? round(values.reduce((sum, value) => sum + value, 0) / values.length, 3) : null,
    over150Count: values.filter((value) => value > policy.thresholds.stutterLatencyMs).length,
    over200Count: values.filter((value) => value > policy.thresholds.tripleInteractionP95Ms).length,
    over600Count: values.filter((value) => value > policy.thresholds.baseInteractionMaxMs).length,
    stutterRatio: values.length ? round(values.filter((value) => value > policy.thresholds.stutterLatencyMs).length / values.length, 5) : 0
  };
}

function phaseSummary(records) {
  const phases = ["textMs", "svgMs", "compositeMs", "totalMs"];
  const result = {};
  for (const phase of phases) {
    const values = records.map((record) => record.phases?.[phase]).filter((value) => typeof value === "number").sort((a, b) => a - b);
    result[phase] = {
      samples: values.length,
      p50: percentile(values, 0.5),
      p95: percentile(values, 0.95),
      max: values.length ? round(Math.max(...values), 3) : null,
      total: round(values.reduce((sum, value) => sum + value, 0), 3)
    };
  }
  return result;
}

function findChromiumExecutable() {
  const candidates = [
    process.env.CHROMIUM_PATH,
    ...policy.chromiumExecutableCandidates,
    "/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome"
  ].filter(Boolean);
  for (const candidate of candidates) {
    if (existsSync(candidate)) return candidate;
  }
  const roots = [process.env.PLAYWRIGHT_BROWSERS_PATH, "/home/liang/.cache/ms-playwright"].filter(Boolean);
  for (const rootPath of roots) {
    if (!existsSync(rootPath)) continue;
    for (const directory of readdirSync(rootPath).sort().reverse()) {
      const candidate = resolve(rootPath, directory, "chrome-linux64/chrome");
      if (existsSync(candidate)) return candidate;
    }
  }
  throw new Error("No local Chromium executable found");
}

function startStaticServer() {
  try {
    unlinkSync(requestLogPath);
  } catch {
    // The log may not exist on the first run.
  }
  try {
    execSync(`fuser -k ${port}/tcp`, { stdio: "ignore" });
  } catch {
    // No existing listener is fine.
  }
  const child = spawn(process.execPath, [resolve(root, "scripts/serve.mjs"), "dist", String(port), requestLogPath], {
    cwd: root,
    env: { ...process.env, PORT: String(port) },
    stdio: ["ignore", "pipe", "pipe"]
  });
  let output = "";
  child.stdout?.on("data", (chunk) => { output += String(chunk); });
  child.stderr?.on("data", (chunk) => { output += String(chunk); });
  child.on("exit", (code) => {
    writeFileSync(resolve(logDir, "server.log"), output + `\nexit=${code}\n`, "utf8");
  });
  return {
    child,
    async waitForHealth() {
      for (let attempt = 0; attempt < 100; attempt += 1) {
        try {
          const response = await fetch(`${baseUrl}/healthz`);
          if (response.ok) return;
        } catch {
          // Server is still starting.
        }
        await sleep(100);
      }
      throw new Error(`Static server did not become healthy: ${output}`);
    },
    async stop() {
      child.kill("SIGTERM");
      await sleep(300);
      if (!child.killed) child.kill("SIGKILL");
    }
  };
}

function readRssKb(pid) {
  try {
    const status = readFileSync(`/proc/${pid}/status`, "utf8");
    const match = status.match(/^VmRSS:\s+(\d+)\s+kB/m);
    return match ? Number(match[1]) : 0;
  } catch {
    return 0;
  }
}

function sampleProcessTree(rootPid) {
  const pids = readdirSync("/proc").filter((name) => /^\d+$/.test(name)).map(Number);
  const childrenByParent = new Map();
  for (const pid of pids) {
    try {
      const stat = readFileSync(`/proc/${pid}/stat`, "utf8");
      const closingParenthesis = stat.lastIndexOf(")");
      const fields = stat.slice(closingParenthesis + 2).split(" ");
      const parentPid = Number(fields[1]);
      if (!childrenByParent.has(parentPid)) childrenByParent.set(parentPid, []);
      childrenByParent.get(parentPid).push(pid);
    } catch {
      // Processes can exit while /proc is being scanned.
    }
  }
  const seen = new Set();
  const queue = [rootPid];
  let rssKb = 0;
  let processCount = 0;
  while (queue.length > 0) {
    const pid = queue.shift();
    if (!pid || seen.has(pid)) continue;
    seen.add(pid);
    processCount += 1;
    rssKb += readRssKb(pid);
    for (const child of childrenByParent.get(pid) ?? []) queue.push(child);
  }
  return { rssMiB: round(rssKb / 1024, 2), processCount };
}

function findChromeRootPid() {
  const candidates = [];
  for (const name of readdirSync("/proc").filter((entry) => /^\d+$/.test(entry))) {
    const pid = Number(name);
    try {
      const cmdline = readFileSync(`/proc/${pid}/cmdline`, "utf8").replaceAll("\0", " ");
      if (!cmdline.includes("chrome-linux64/chrome") || cmdline.includes("--type=")) continue;
      const profileMatch = cmdline.match(/--user-data-dir=([^\s]+)/);
      candidates.push({ pid, profile: profileMatch?.[1] ?? "", cmdline });
    } catch {
      // Process exited during scan.
    }
  }
  const ours = candidates.filter((candidate) => candidate.profile.includes(root) || candidate.cmdline.includes(root));
  const selected = ours.sort((a, b) => b.pid - a.pid)[0] ?? candidates.sort((a, b) => b.pid - a.pid)[0];
  return selected?.pid ?? process.pid;
}

class RssMonitor {
  constructor(rootPid) {
    this.rootPid = rootPid;
    this.samples = [];
    this.peakRssMiB = 0;
    this.timer = setInterval(() => {
      const sample = sampleProcessTree(this.rootPid);
      this.samples.push({ at: performance.now(), ...sample });
      this.peakRssMiB = Math.max(this.peakRssMiB, sample.rssMiB);
    }, 250);
    this.timer.unref?.();
  }
  current() {
    const sample = sampleProcessTree(this.rootPid);
    this.peakRssMiB = Math.max(this.peakRssMiB, sample.rssMiB);
    return sample;
  }
  stop() {
    clearInterval(this.timer);
    return { peakRssMiB: round(this.peakRssMiB, 2), samples: this.samples };
  }
}

function attachPageListeners(page, scenarioId, sink) {
  page.on("request", (request) => {
    const url = request.url();
    sink.requestEvents.push({ scenarioId, url, resourceType: request.resourceType() });
    if (/^https?:\/\//.test(url) && !url.startsWith(baseUrl)) {
      sink.externalRequests.push({ scenarioId, url, resourceType: request.resourceType() });
    }
  });
  page.on("pageerror", (error) => {
    sink.pageErrors.push({ scenarioId, message: error.message, stack: error.stack ?? null });
  });
  page.on("console", (message) => {
    if (message.type() === "error") sink.consoleErrors.push({ scenarioId, text: message.text() });
  });
}

async function openReadyPage(browser, options, sink) {
  const context = await browser.newContext({
    viewport: { width: options.viewport.width, height: options.viewport.height },
    deviceScaleFactor: options.dpr,
    locale: policy.locale,
    timezoneId: policy.timezone,
    colorScheme: "light"
  });
  const page = await context.newPage();
  attachPageListeners(page, options.scenarioId, sink);
  await page.goto(options.url, { waitUntil: "commit", timeout: 20000 });
  await page.waitForFunction(() => Boolean(window.__posterLab?.getReady()?.ready), null, { timeout: 20000 });
  const ready = await page.evaluate(() => window.__posterLab.getReady());
  return { context, page, ready };
}

async function targetPoint(page, role, ordinal) {
  const id = await page.evaluate(({ role: targetRole, ordinal: targetOrdinal }) => window.__posterLab.findTarget(targetRole, targetOrdinal), { role, ordinal });
  if (!id) throw new Error(`Sequence target missing: ${role}:${ordinal}`);
  const rect = await page.evaluate((targetId) => window.__posterLab.getFragmentScreenRect(targetId), id);
  if (!rect) throw new Error(`Screen rect missing for ${id}`);
  const box = await page.locator("#poster-canvas").boundingBox();
  if (!box) throw new Error("Canvas bounding box missing");
  return { id, x: box.x + rect.cx, y: box.y + rect.cy, rect, box };
}

async function runSequence(page, context, startDpr, persistentCdp = null) {
  let currentDpr = startDpr;
  const cdp = persistentCdp ?? (await context.newCDPSession(page));
  for (const step of sequence.steps) {
    if (step.type === "zoom") {
      await page.click(`button[data-zoom="${step.zoom}"]`);
      await page.evaluate(() => window.__posterLab.waitForSettled());
    } else if (step.type === "drag") {
      const point = await targetPoint(page, step.targetRole, step.targetOrdinal);
      const camera = await page.evaluate(() => window.__posterLab.getCurrentCamera());
      const screenDeltaX = step.dxCssAtZoomOne * camera.zoom;
      const screenDeltaY = step.dyCssAtZoomOne * camera.zoom;
      await page.mouse.move(point.x, point.y);
      await sleep(25);
      await page.mouse.down();
      await sleep(20);
      for (let index = 1; index <= step.steps; index += 1) {
        const ratio = index / step.steps;
        await page.mouse.move(point.x + screenDeltaX * ratio, point.y + screenDeltaY * ratio, { steps: 1 });
        await sleep(10);
      }
      await page.mouse.up();
      await page.evaluate(() => window.__posterLab.waitForSettled());
    } else if (step.type === "dpr-switch") {
      const targetDpr = currentDpr === 1 ? 2 : 1;
      const viewport = page.viewportSize() ?? { width: 1280, height: 800 };
      await cdp.send("Emulation.setDeviceMetricsOverride", {
        width: viewport.width,
        height: viewport.height,
        deviceScaleFactor: targetDpr,
        mobile: false
      });
      await page.waitForFunction((wanted) => window.devicePixelRatio === wanted, targetDpr, { timeout: 5000 });
      await page.evaluate((wanted) => window.__posterLab.syncViewport(`cdp-dpr-${wanted}`), targetDpr);
      await page.evaluate(() => window.__posterLab.waitForSettled());
      currentDpr = targetDpr;
    } else if (step.type === "layer-action") {
      const point = await targetPoint(page, step.targetRole, step.targetOrdinal);
      await page.mouse.click(point.x, point.y);
      await sleep(60);
      await page.click(`button[data-action="${step.action}"]`);
      await page.evaluate(() => window.__posterLab.waitForSettled());
    }
  }
  return { finalDpr: currentDpr, cdp };
}

async function runMemoryRounds(page, rootPid) {
  const samples = [];
  for (let roundIndex = 1; roundIndex <= policy.memoryRounds; roundIndex += 1) {
    for (const zoom of [0.75, 1, 1.25, 1.5, 1]) {
      await page.click(`button[data-zoom="${zoom}"]`);
      await page.evaluate(() => window.__posterLab.waitForSettled());
    }
    const point = await targetPoint(page, "primary-text", 7);
    const camera = await page.evaluate(() => window.__posterLab.getCurrentCamera());
    const deltaX = (10 + roundIndex * 1.5) * camera.zoom;
    const deltaY = (5 + roundIndex) * camera.zoom;
    await page.mouse.move(point.x, point.y);
    await page.mouse.down();
    for (let index = 1; index <= 4; index += 1) {
      const ratio = index / 4;
      await page.mouse.move(point.x + deltaX * ratio, point.y + deltaY * ratio, { steps: 1 });
      await sleep(8);
    }
    await page.mouse.up();
    await page.evaluate(() => window.__posterLab.waitForSettled());
    await page.evaluate(() => {
      if (typeof window.gc === "function") window.gc();
    });
    await sleep(80);
    const rss = sampleProcessTree(rootPid);
    const telemetry = await page.evaluate(() => window.__posterLab.getMemoryTelemetry());
    samples.push({
      round: roundIndex,
      rssMiB: rss.rssMiB,
      processCount: rss.processCount,
      jsHeapUsedMiB: telemetry.jsHeap ? round(telemetry.jsHeap.usedJSHeapSize / 1048576, 2) : null,
      jsHeapTotalMiB: telemetry.jsHeap ? round(telemetry.jsHeap.totalJSHeapSize / 1048576, 2) : null,
      layerCacheCount: telemetry.layerCacheCount
    });
  }
  const first = samples[0]?.rssMiB ?? 0;
  const last = samples.at(-1)?.rssMiB ?? 0;
  const growth = last - first;
  const maxStepGrowth = Math.max(0, ...samples.slice(1).map((sample, index) => sample.rssMiB - samples[index].rssMiB));
  const slope = (() => {
    const x = samples.map((_, index) => index + 1);
    const y = samples.map((sample) => sample.rssMiB);
    const meanX = x.reduce((sum, value) => sum + value, 0) / x.length;
    const meanY = y.reduce((sum, value) => sum + value, 0) / y.length;
    const denominator = x.reduce((sum, value) => sum + (value - meanX) ** 2, 0);
    return denominator === 0 ? 0 : round(x.reduce((sum, value, index) => sum + (value - meanX) * (y[index] - meanY), 0) / denominator, 3);
  })();
  return { samples, firstRssMiB: first, lastRssMiB: last, roundGrowthMiB: round(growth, 2), maxStepGrowthMiB: round(maxStepGrowth, 2), rssSlopeMiBPerRound: slope };
}

function compareExpectedDocument(shareDoc, expected) {
  const actualById = new Map(shareDoc.fragments.map((fragment) => [fragment.id, fragment]));
  const mismatches = [];
  for (const row of expected.fragments) {
    const actual = actualById.get(row.id);
    if (!actual) {
      mismatches.push({ fragmentId: row.id, field: "missing", expected: row });
      continue;
    }
    if (round(actual.x, 3) !== row.x || round(actual.y, 3) !== row.y) {
      mismatches.push({ fragmentId: row.id, field: "position", expected: { x: row.x, y: row.y }, actual: { x: round(actual.x, 3), y: round(actual.y, 3) } });
    }
    if (shareDoc.layerOrder[row.orderIndex] !== row.id) {
      mismatches.push({ fragmentId: row.id, field: "orderIndex", expected: row.orderIndex, actual: shareDoc.layerOrder.indexOf(row.id) });
    }
  }
  const orderMatch = JSON.stringify(shareDoc.layerOrder) === JSON.stringify(expected.layerOrder);
  return { match: mismatches.length === 0 && orderMatch, mismatchCount: mismatches.length + (orderMatch ? 0 : 1), orderMatch, mismatches: mismatches.slice(0, 30) };
}

function compareSnapshots(tierId, editor, share) {
  const editorById = new Map(editor.fragments.map((fragment) => [fragment.id, fragment]));
  const rows = [];
  let mismatchCount = 0;
  for (const shareFragment of share.fragments) {
    const editorFragment = editorById.get(shareFragment.id);
    const mismatchFields = [];
    if (!editorFragment) {
      mismatchFields.push("missing-editor-fragment");
      rows.push({ pairId: `session-${tierId}`, tier: tierId, fragmentId: shareFragment.id, type: shareFragment.type, match: false, mismatchFields, editor: null, share: shareFragment });
    } else {
      const layerOrderMatch = editor.layerOrder[shareFragment.orderIndex] === shareFragment.id && editorFragment.orderIndex === shareFragment.orderIndex;
      const positionMatch = editorFragment.x === shareFragment.x && editorFragment.y === shareFragment.y && editorFragment.w === shareFragment.w && editorFragment.h === shareFragment.h && editorFragment.z === shareFragment.z;
      const screenMatch = JSON.stringify(editorFragment.screen) === JSON.stringify(shareFragment.screen);
      const styleMatch = JSON.stringify(editorFragment.style) === JSON.stringify(shareFragment.style);
      const clarityMatch = editorFragment.clarity.pass === shareFragment.clarity.pass && editorFragment.clarity.edgeTransitionPx === shareFragment.clarity.edgeTransitionPx && editorFragment.clarity.edgeContrast === shareFragment.clarity.edgeContrast && editorFragment.clarity.score === shareFragment.clarity.score;
      const pixelHashMatch = editorFragment.pixelHash === shareFragment.pixelHash;
      if (!layerOrderMatch) mismatchFields.push("layer-order");
      if (!positionMatch) mismatchFields.push("position");
      if (!screenMatch) mismatchFields.push("screen-rect");
      if (!styleMatch) mismatchFields.push("style");
      if (!clarityMatch) mismatchFields.push("clarity");
      if (!pixelHashMatch) mismatchFields.push("pixel-hash");
      rows.push({
        pairId: `session-${tierId}`,
        tier: tierId,
        fragmentId: shareFragment.id,
        type: shareFragment.type,
        layerOrderMatch,
        positionMatch,
        screenMatch,
        styleMatch,
        clarityMatch,
        pixelHashMatch,
        match: mismatchFields.length === 0,
        mismatchFields,
        editor: {
          orderIndex: editorFragment.orderIndex,
          z: editorFragment.z,
          position: { x: editorFragment.x, y: editorFragment.y, w: editorFragment.w, h: editorFragment.h },
          screen: editorFragment.screen,
          style: editorFragment.style,
          clarity: editorFragment.clarity,
          pixelHash: editorFragment.pixelHash
        },
        share: {
          orderIndex: shareFragment.orderIndex,
          z: shareFragment.z,
          position: { x: shareFragment.x, y: shareFragment.y, w: shareFragment.w, h: shareFragment.h },
          screen: shareFragment.screen,
          style: shareFragment.style,
          clarity: shareFragment.clarity,
          pixelHash: shareFragment.pixelHash
        }
      });
    }
    if (mismatchFields.length > 0) mismatchCount += 1;
  }
  const cameraMatch = JSON.stringify(editor.camera) === JSON.stringify(share.camera);
  const backingMatch = JSON.stringify(editor.backing) === JSON.stringify(share.backing);
  const viewportMatch = JSON.stringify(editor.viewport) === JSON.stringify(share.viewport);
  const orderArrayMatch = JSON.stringify(editor.layerOrder) === JSON.stringify(share.layerOrder);
  return {
    rows,
    summary: {
      tier: tierId,
      comparedRows: rows.length,
      mismatchCount,
      cameraMatch,
      backingMatch,
      viewportMatch,
      orderArrayMatch,
      allMatch: mismatchCount === 0 && cameraMatch && backingMatch && viewportMatch && orderArrayMatch && editor.buildId === share.buildId
    }
  };
}

async function main() {
  const server = startStaticServer();
  await server.waitForHealth();
  const chromiumExecutable = findChromiumExecutable();
  process.env.LD_LIBRARY_PATH = [resolve(root, policy.chromiumLibraryDir), process.env.LD_LIBRARY_PATH].filter(Boolean).join(":");
  process.env.XDG_DATA_HOME = policy.fontDataHome;

  const sink = { requestEvents: [], externalRequests: [], pageErrors: [], consoleErrors: [] };
  const drawRecords = [];
  const bufferAccounts = [];
  const comparisonRows = [];
  const scenarioResults = [];
  const pairResults = [];
  const memoryResults = {};
  let browser;
  let monitor;
  let chromiumVersion = "";
  let pairRootPid = process.pid;
  const phasePeaks = {};
  const launchBrowser = () => chromium.launch({
    headless: true,
    executablePath: chromiumExecutable,
    chromiumSandbox: false,
    args: [
      "--no-sandbox",
      "--disable-dev-shm-usage",
      "--force-color-profile=srgb",
      "--js-flags=--expose-gc",
      "--disable-background-timer-throttling",
      "--disable-renderer-backgrounding",
      "--disable-backgrounding-occluded-windows",
      "--enable-precise-memory-info"
    ]
  });

  try {
    browser = await launchBrowser();
    chromiumVersion = browser.version();
    monitor = new RssMonitor(findChromeRootPid());

    for (const tierConfig of policy.corpusTiers) {
      for (const viewport of policy.viewports) {
        for (const dpr of viewport.dprTiers) {
          const scenarioId = `${tierConfig.id}-${viewport.id}-dpr${dpr}`;
          const { context, page, ready } = await openReadyPage(browser, {
            viewport,
            dpr,
            scenarioId,
            url: `${baseUrl}/?scale=${tierConfig.id}&scenario=${scenarioId}`
          }, sink);
          drawRecords.push(...(await page.evaluate(() => window.__posterLab.drainDrawRecords())));
          await page.screenshot({ path: resolve(screenshotDir, `${scenarioId}-initial.png`), fullPage: false });
          const sequenceResult = await runSequence(page, context, dpr);
          await page.evaluate(() => window.__posterLab.waitForSettled());
          drawRecords.push(...(await page.evaluate(() => window.__posterLab.drainDrawRecords())));
          const scenarioAccounts = await page.evaluate(() => window.__posterLab.drainBufferAccounts());
          bufferAccounts.push(...scenarioAccounts);
          const telemetry = await page.evaluate(() => window.__posterLab.getMemoryTelemetry());
          const finalSnapshot = await page.evaluate(() => window.__posterLab.getComparisonSnapshot());
          drawRecords.push(...(await page.evaluate(() => window.__posterLab.drainDrawRecords())));
          const sequenceRecords = drawRecords.filter((record) => record.scenario === scenarioId);
          const interactionStats = latencySummary(sequenceRecords.filter((record) => ["drag-move", "zoom", "zoom-button", "zoom-in", "zoom-out", "wheel", "bring-to-front", "move-forward", "move-backward", "send-to-back"].includes(record.action)));
          const allInputStats = latencySummary(sequenceRecords);
          const bufferForScenario = scenarioAccounts.filter((account) => account.scenario === scenarioId);
          const budgetBreaches = bufferForScenario.filter((account) => !account.withinBudget);
          const readyMs = ready?.firstScreen.readyMsSinceNavigation ?? null;
          const firstScreenPass = readyMs !== null && readyMs <= policy.thresholds.firstScreenReadyMs && ready?.firstScreen.visibleShare >= 1;
          scenarioResults.push({
            scenarioId,
            tier: tierConfig.id,
            viewport: viewport.id,
            viewportSize: { width: viewport.width, height: viewport.height },
            dpr,
            finalDpr: sequenceResult.finalDpr,
            buildId: ready?.buildId ?? manifest.buildId,
            readyMsSinceNavigation: readyMs,
            firstScreen: ready?.firstScreen ?? null,
            clarity: ready?.clarity ?? null,
            finalClaritySummary: finalSnapshot.claritySummary,
            finalClarityFailures: finalSnapshot.fragments
              .filter((fragment) => fragment.screen.visible && !fragment.clarity.pass)
              .slice(0, 20)
              .map((fragment) => ({ id: fragment.id, type: fragment.type, reasons: fragment.clarity.reasons, edgeTransitionPx: fragment.clarity.edgeTransitionPx, edgeContrast: fragment.clarity.edgeContrast })),
            firstScreenPass,
            interactionStats,
            allInputStats,
            phaseStats: phaseSummary(sequenceRecords),
            bufferCount: bufferForScenario.length,
            latestBuffer: bufferForScenario.at(-1) ?? null,
            budgetBreachCount: budgetBreaches.length,
            budgetBreaches,
            memoryTelemetry: telemetry,
            screenshotInitial: `artifacts/screenshots/${scenarioId}-initial.png`,
            screenshotFinal: `artifacts/screenshots/${scenarioId}-final.png`
          });
          await page.screenshot({ path: resolve(screenshotDir, `${scenarioId}-final.png`), fullPage: false });
          await context.close();
          await sleep(100);
        }
      }
    }

    const matrixMonitorSummary = monitor.stop();
    phasePeaks.matrixBrowserPeakRssMiB = matrixMonitorSummary.peakRssMiB;
    await browser.close();
    browser = undefined;

    browser = await launchBrowser();
    chromiumVersion = browser.version();
    pairRootPid = findChromeRootPid();
    monitor = new RssMonitor(pairRootPid);

    for (const tierId of policy.matrix.runSessionPairs ? policy.matrix.runSessionPairs : []) {
      const viewport = policy.viewports.find((item) => item.id === policy.matrix.sessionPairViewport);
      const dpr = policy.matrix.sessionPairDpr;
      const editorScenario = `session-editor-${tierId}`;
      const editor = await openReadyPage(browser, {
        viewport,
        dpr,
        scenarioId: editorScenario,
        url: `${baseUrl}/?scale=${tierId}&scenario=${editorScenario}`
      }, sink);
      drawRecords.push(...(await editor.page.evaluate(() => window.__posterLab.drainDrawRecords())));
      const pairCdp = await editor.context.newCDPSession(editor.page);
      await runSequence(editor.page, editor.context, dpr, pairCdp);
      await editor.page.evaluate(() => window.__posterLab.waitForSettled());
      drawRecords.push(...(await editor.page.evaluate(() => window.__posterLab.drainDrawRecords())));
      bufferAccounts.push(...(await editor.page.evaluate(() => window.__posterLab.drainBufferAccounts())));
      await pairCdp.send("Emulation.setDeviceMetricsOverride", { width: viewport.width, height: viewport.height, deviceScaleFactor: dpr, mobile: false });
      await editor.page.waitForFunction((wanted) => window.devicePixelRatio === wanted, dpr, { timeout: 5000 });
      await editor.page.evaluate((wanted) => window.__posterLab.syncViewport(`restore-dpr-${wanted}`), dpr);
      await editor.page.evaluate(() => window.__posterLab.waitForSettled());
      drawRecords.push(...(await editor.page.evaluate(() => window.__posterLab.drainDrawRecords())));
      bufferAccounts.push(...(await editor.page.evaluate(() => window.__posterLab.drainBufferAccounts())));
      const editorSnapshot = await editor.page.evaluate(() => window.__posterLab.getComparisonSnapshot());
      drawRecords.push(...(await editor.page.evaluate(() => window.__posterLab.drainDrawRecords())));
      const shareDocument = await editor.page.evaluate(() => window.__posterLab.exportShareDocument());
      const sharePath = resolve(root, `dist/share/session-${tierId}.json`);
      writeFileSync(sharePath, `${JSON.stringify(shareDocument, null, 2)}\n`, "utf8");
      const expectedCheck = compareExpectedDocument(shareDocument, expectedEdits[tierId]);
      await editor.page.screenshot({ path: resolve(screenshotDir, `session-${tierId}-editor.png`), fullPage: false });

      await editor.context.close();

      const shareScenario = `session-share-${tierId}`;
      const share = await openReadyPage(browser, {
        viewport,
        dpr,
        scenarioId: shareScenario,
        url: `${baseUrl}/?share=session-${tierId}&scenario=${shareScenario}`
      }, sink);
      drawRecords.push(...(await share.page.evaluate(() => window.__posterLab.drainDrawRecords())));
      bufferAccounts.push(...(await share.page.evaluate(() => window.__posterLab.drainBufferAccounts())));
      const shareSnapshot = await share.page.evaluate(() => window.__posterLab.getComparisonSnapshot());
      drawRecords.push(...(await share.page.evaluate(() => window.__posterLab.drainDrawRecords())));
      await share.page.screenshot({ path: resolve(screenshotDir, `session-${tierId}-share.png`), fullPage: false });
      await share.context.close();

      const comparison = compareSnapshots(tierId, editorSnapshot, shareSnapshot);
      comparisonRows.push(...comparison.rows);
      pairResults.push({ tier: tierId, expectedCheck, comparison: comparison.summary });

      if (tierId === "triple") {
        const memoryScenario = "memory-editor-triple";
        const memoryPage = await openReadyPage(browser, {
          viewport,
          dpr,
          scenarioId: memoryScenario,
          url: `${baseUrl}/?scale=triple&scenario=${memoryScenario}`
        }, sink);
        drawRecords.push(...(await memoryPage.page.evaluate(() => window.__posterLab.drainDrawRecords())));
        const memory = await runMemoryRounds(memoryPage.page, pairRootPid);
        drawRecords.push(...(await memoryPage.page.evaluate(() => window.__posterLab.drainDrawRecords())));
        bufferAccounts.push(...(await memoryPage.page.evaluate(() => window.__posterLab.drainBufferAccounts())));
        await memoryPage.page.screenshot({ path: resolve(screenshotDir, "memory-triple-final.png"), fullPage: false });
        await memoryPage.context.close();
        memoryResults.tripleDesktopSession = memory;
      }
    }

    const pairMonitorSummary = monitor.stop();
    phasePeaks.pairBrowserPeakRssMiB = pairMonitorSummary.peakRssMiB;
    const overallPeakRssMiB = Math.max(phasePeaks.matrixBrowserPeakRssMiB ?? 0, phasePeaks.pairBrowserPeakRssMiB ?? 0);
    await browser.close();
    browser = undefined;

    writeJsonl(resolve(artifactsDir, "poster-buffer-ledger.jsonl"), bufferAccounts);
    writeJsonl(resolve(artifactsDir, "poster-draw-records.jsonl"), drawRecords);
    writeJsonl(resolve(artifactsDir, "poster-session-comparison.jsonl"), comparisonRows);
    writeFileSync(resolve(artifactsDir, "poster-memory.json"), `${JSON.stringify({
      policyVersion: policy.policyVersion,
      browserPeakRssMiB: overallPeakRssMiB,
      browserPeakLimitMiB: policy.thresholds.browserPeakRssMiBMax,
      phasePeaks,
      pairMonitorSampleCount: pairMonitorSummary.samples.length,
      ...memoryResults
    }, null, 2)}\n`, "utf8");
    writeFileSync(resolve(artifactsDir, "poster-matrix.json"), `${JSON.stringify({
      schema: "poster-matrix-result/v1",
      generatedAt: new Date().toISOString(),
      buildId: manifest.buildId,
      sourceFingerprint: manifest.sourceFingerprint,
      chromiumExecutable,
      chromiumVersion,
      playwrightVersion: readFileSync(resolve(root, "node_modules/playwright/package.json"), "utf8") ? JSON.parse(readFileSync(resolve(root, "node_modules/playwright/package.json"), "utf8")).version : null,
      baseUrl,
      scenarioCount: scenarioResults.length,
      scenarios: scenarioResults,
      sessionPairs: pairResults,
      memory: memoryResults,
      recordCounts: { bufferAccounts: bufferAccounts.length, drawRecords: drawRecords.length, comparisonRows: comparisonRows.length, requestEvents: sink.requestEvents.length },
      sink: { externalRequests: sink.externalRequests, pageErrors: sink.pageErrors, consoleErrors: sink.consoleErrors.slice(0, 100) }
    }, null, 2)}\n`, "utf8");
    writeFileSync(resolve(artifactsDir, "browser-audit.json"), `${JSON.stringify({
      buildId: manifest.buildId,
      chromium: { executablePath: chromiumExecutable, version: chromiumVersion },
      scenarios: scenarioResults.map((item) => ({ id: item.scenarioId, readyMs: item.readyMsSinceNavigation, firstScreenPass: item.firstScreenPass, interaction: item.interactionStats, budgetBreachCount: item.budgetBreachCount })),
      sessionPairs: pairResults,
      externalRequests: sink.externalRequests,
      pageErrors: sink.pageErrors,
      consoleErrors: sink.consoleErrors
    }, null, 2)}\n`, "utf8");

    console.log(`audit complete: ${scenarioResults.length} scenarios, ${drawRecords.length} draw records, ${bufferAccounts.length} buffer accounts, ${comparisonRows.length} comparison rows`);
    for (const scenario of scenarioResults) {
      console.log(`${scenario.scenarioId}: ready=${scenario.readyMsSinceNavigation}ms visible=${scenario.firstScreen?.visibleFragments}/${scenario.firstScreen?.totalFragments} p95=${scenario.interactionStats.p95Ms} max=${scenario.interactionStats.maxMs} slow=${scenario.interactionStats.over150Count}/${scenario.interactionStats.interactionSamples} budgetBreach=${scenario.budgetBreachCount}`);
    }
    for (const pair of pairResults) console.log(`session ${pair.tier}: expected=${pair.expectedCheck.match} comparison=${pair.comparison.allMatch} mismatches=${pair.comparison.mismatchCount}`);
    if (memoryResults.tripleDesktopSession) console.log(`memory triple: pair peak=${pairMonitorSummary.peakRssMiB}MiB overall peak=${overallPeakRssMiB}MiB round growth=${memoryResults.tripleDesktopSession.roundGrowthMiB}MiB slope=${memoryResults.tripleDesktopSession.rssSlopeMiBPerRound}`);
  } finally {
    monitor?.stop();
    if (browser) await browser.close().catch(() => {});
    await server.stop();
  }
}

main().catch((error) => {
  console.error("[poster-audit] failed", error);
  process.exitCode = 1;
});
