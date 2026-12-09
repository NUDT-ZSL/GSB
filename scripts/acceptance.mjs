import { chromium } from "playwright-core";
import {
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createHash } from "node:crypto";
import { startStaticServer } from "./serve.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const ARTIFACTS = join(ROOT, "artifacts");
const RAW_DIR = join(ARTIFACTS, "raw");
const SHOT_DIR = join(ARTIFACTS, "screenshots");
const REPORT_DIR = join(ARTIFACTS, "reports");
mkdirSync(RAW_DIR, { recursive: true });
mkdirSync(SHOT_DIR, { recursive: true });
mkdirSync(REPORT_DIR, { recursive: true });

const LIMITS = {
  firstCorrectMs: 2000,
  unstyledWindowMs: 300,
  criticalBytes: 420 * 1024,
  imeP95Ms: 60,
  imeMaxMs: 220,
  overThresholdRatio: 0.03,
  fallbackImeP95Ms: 80,
  clsTotal: 0.1,
  rowJumps: 0,
  firstRatio: 1.55,
  imeRatio: 1.65,
  bytesRatio: 1.4,
};

const SCENARIOS = [
  {
    id: "baseline-6m-240",
    label: "6 Mbps / RTT 150 ms / 240 行",
    batchPath: "/data/batch-240/index.json",
    expectedEntries: 240,
    downThroughput: 6_000_000 / 8,
    upThroughput: 1_000_000 / 8,
    latency: 150,
    primary: true,
  },
  {
    id: "base-1m-240",
    label: "1 Mbps / RTT 150 ms / 240 行",
    batchPath: "/data/batch-240/index.json",
    expectedEntries: 240,
    downThroughput: 1_000_000 / 8,
    upThroughput: 1_000_000 / 8,
    latency: 150,
    networkTier: "1m",
  },
  {
    id: "scale3-1m-720",
    label: "1 Mbps / RTT 150 ms / 720 行（三倍）",
    batchPath: "/data/batch-720/index.json",
    expectedEntries: 720,
    downThroughput: 1_000_000 / 8,
    upThroughput: 1_000_000 / 8,
    latency: 150,
    stress: true,
  },
];

function sha256File(path) {
  return createHash("sha256").update(readFileSync(path)).digest("hex");
}

function writeJson(path, value) {
  writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

function writeJsonl(path, rows) {
  writeFileSync(path, `${rows.map((row) => JSON.stringify(row)).join("\n")}${rows.length ? "\n" : ""}`, "utf8");
}

function percentile(values, percentileValue) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((left, right) => left - right);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil((percentileValue / 100) * sorted.length) - 1));
  return Number(sorted[index].toFixed(3));
}

function summarize(values) {
  const numbers = values.map((value) => Number(value));
  return {
    count: numbers.length,
    p50: percentile(numbers, 50),
    p95: percentile(numbers, 95),
    max: Number(Math.max(0, ...numbers).toFixed(3)),
    min: Number(Math.min(0, ...numbers).toFixed(3)),
    over60: numbers.filter((value) => value > 60).length,
    over80: numbers.filter((value) => value > 80).length,
  };
}

function findChromium() {
  const candidates = [
    process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
    "/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/opt/google/chrome/chrome",
  ].filter(Boolean);
  return candidates.find((path) => existsSync(path));
}

function chromiumEnv() {
  const libPath = "/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu";
  return {
    ...process.env,
    FONTCONFIG_FILE: fontConfigFile,
    LD_LIBRARY_PATH: `${libPath}${process.env.LD_LIBRARY_PATH ? `:${process.env.LD_LIBRARY_PATH}` : ""}`,
  };
}

let fontConfigFile = join(ARTIFACTS, "fontconfig", "fonts.conf");

function ensureFontConfig() {
  const configDir = join(ARTIFACTS, "fontconfig");
  mkdirSync(configDir, { recursive: true });
  const candidateDirs = [
    join(ROOT, "vendor", "fonts"),
    "/home/liang/.local/share/fonts",
    "/home/liang/.fonts",
    "/home/liang/.feedback/runtime-home/85c6775406aedd52f5dfc92ff3ab0a1869a80b6021eaf7fe51aa03b8f44a10b1/.fonts",
    "/home/liang/.feedback/runtime-home/891f22c9ac6653c99d0fc531e78e40d06d73f4b16c1474a33394323036289066/.local/share/fonts",
  ].filter((directory) => existsSync(directory));
  const xml = `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>
${candidateDirs.map((directory) => `  <dir>${directory}</dir>`).join("\n")}
  <cachedir>/tmp/braille-fontconfig-cache</cachedir>
</fontconfig>
`;
  fontConfigFile = join(configDir, "fonts.conf");
  writeFileSync(fontConfigFile, xml, "utf8");
  return fontConfigFile;
}

function collectBuildIdentity(sequence) {
  const identityPath = join(ARTIFACTS, "build-identity.latest.json");
  const identity = JSON.parse(readFileSync(identityPath, "utf8"));
  const distIndexPath = join(ROOT, "dist", "index.html");
  const distIndex = readFileSync(distIndexPath, "utf8");
  const assetsDir = join(ROOT, "dist", "assets");
  const distAssets = readdirSync(assetsDir).map((fileName) => {
    const path = join(assetsDir, fileName);
    return { file: `assets/${fileName}`, bytes: statSync(path).size, sha256: sha256File(path) };
  });
  const referencedAssets = [...distIndex.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)].map((match) => match[1]);
  const sampleManifest = JSON.parse(readFileSync(join(ROOT, "public", "data", "sample-manifest.json"), "utf8"));
  const vendorFontsDir = join(ROOT, "vendor", "fonts");
  const vendorAssets = existsSync(vendorFontsDir)
    ? readdirSync(vendorFontsDir)
        .filter((fileName) => /\.(ttf|ttc|otf|woff2?)$/i.test(fileName))
        .map((fileName) => {
          const path = join(vendorFontsDir, fileName);
          return { path: `vendor/fonts/${fileName}`, bytes: statSync(path).size, sha256: sha256File(path) };
        })
    : [];
  return {
    ...identity,
    acceptanceCollectedAt: new Date().toISOString(),
    distIndexSha256: sha256File(distIndexPath),
    distIndexBytes: statSync(distIndexPath).size,
    distAssets,
    referencedAssets,
    sampleManifest,
    vendorAssets,
    sequenceCounts: {
      sequenceId: sequence.sequenceId,
      sessions: sequence.compositionEventCount,
      commit: sequence.commitCount,
      cancel: sequence.cancelCount,
    },
  };
}

function createNetworkCollector(cdp) {
  const requests = new Map();
  cdp.on("Network.requestWillBeSent", (event) => {
    requests.set(event.requestId, {
      requestId: event.requestId,
      url: event.request.url,
      method: event.request.method,
      resourceType: event.type,
      initiator: event.initiator?.type ?? null,
      startCdp: event.timestamp,
      wallTime: event.wallTime ?? null,
      status: null,
      mimeType: null,
      protocol: null,
      contentLength: null,
      cdpEncodedBytes: null,
      finished: false,
      failed: false,
      errorText: null,
      endCdp: null,
    });
  });
  cdp.on("Network.responseReceived", (event) => {
    const record = requests.get(event.requestId);
    if (!record) return;
    record.status = event.response.status;
    record.mimeType = event.response.mimeType;
    record.protocol = event.response.protocol ?? null;
    record.cdpEncodedBytes = event.response.encodedDataLength ?? null;
    const contentLength = event.response.headers["Content-Length"] ?? event.response.headers["content-length"];
    record.contentLength = contentLength ? Number(contentLength) : null;
  });
  cdp.on("Network.loadingFinished", (event) => {
    const record = requests.get(event.requestId);
    if (!record) return;
    record.finished = true;
    record.endCdp = event.timestamp;
    if (typeof event.encodedDataLength === "number") record.cdpEncodedBytes = event.encodedDataLength;
  });
  cdp.on("Network.loadingFailed", (event) => {
    const record = requests.get(event.requestId);
    if (!record) return;
    record.failed = true;
    record.errorText = event.errorText ?? "failed";
    record.endCdp = event.timestamp;
  });
  return { list: () => [...requests.values()] };
}

function expectedSignature(cells, cellCount = 12) {
  const padded = [...cells, ...Array.from({ length: cellCount }, () => 0)].slice(0, cellCount);
  return padded.map((mask) => String.fromCodePoint(0x2800 + (mask & 0x3f))).join("");
}

function findResourceView(resourceTiming, networkRecords, buildIdentity, { role, matcher }) {
  const timing = resourceTiming.find((entry) => matcher(entry.name));
  const network = networkRecords.find((record) => matcher(record.url));
  const declared = buildIdentity.resources.find((resource) => matcher(`/${resource.path}`));
  return {
    role,
    url: timing?.name ?? network?.url ?? null,
    requested: Boolean(timing || network),
    timing: timing
      ? {
          startTime: Number(timing.startTime.toFixed(3)),
          requestStart: Number(timing.requestStart.toFixed(3)),
          responseStart: Number(timing.responseStart.toFixed(3)),
          responseEnd: Number(timing.responseEnd.toFixed(3)),
          transferSize: timing.transferSize,
          encodedBodySize: timing.encodedBodySize,
          decodedBodySize: timing.decodedBodySize,
          initiatorType: timing.initiatorType,
          protocol: timing.nextHopProtocol,
        }
      : null,
    cdp: network
      ? {
          status: network.status,
          mimeType: network.mimeType,
          protocol: network.protocol,
          cdpEncodedBytes: network.cdpEncodedBytes,
          contentLength: network.contentLength,
          startCdp: network.startCdp,
          endCdp: network.endCdp,
          initiator: network.initiator,
        }
      : null,
    bytesTransfer: timing?.transferSize ?? null,
    bytesEncodedBody: timing?.encodedBodySize ?? null,
    bytesCdp: network?.cdpEncodedBytes ?? network?.contentLength ?? null,
    declaredBytes: declared?.bytes ?? null,
    declaredSha256: declared?.sha256 ?? null,
  };
}

async function runScenario(config, buildIdentity, sequence) {
  const scenarioId = config.id;
  const serverLogs = [];
  const server = await startStaticServer(join(ROOT, "dist"), {
    port: 0,
    onRequest: (log) => serverLogs.push({ scenario: scenarioId, ...log }),
  });

  const profileDir = join(ARTIFACTS, "browser-profiles", scenarioId);
  rmSync(profileDir, { recursive: true, force: true });
  mkdirSync(profileDir, { recursive: true });
  const chromiumPath = findChromium();
  if (!chromiumPath) throw new Error("未找到真实 Chromium 可执行文件");
  const context = await chromium.launchPersistentContext(profileDir, {
    executablePath: chromiumPath,
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
    env: chromiumEnv(),
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
    locale: "zh-CN",
  });
  const browserVersion = context.browser()?.version() ?? "unknown";
  const page = context.pages()[0] ?? (await context.newPage());
  const consoleMessages = [];
  const pageErrors = [];
  page.on("console", (message) => {
    consoleMessages.push({ type: message.type(), text: message.text(), location: message.location() ?? null });
  });
  page.on("pageerror", (error) => pageErrors.push(String(error)));

  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: config.latency,
    downloadThroughput: config.downThroughput,
    uploadThroughput: config.upThroughput,
    packetLoss: 0,
  });
  const network = createNetworkCollector(cdp);

  const url = `${server.url}/?batch=${encodeURIComponent(config.batchPath)}&observation=${scenarioId}`;
  const navigationAt = new Date().toISOString();
  let navigationError = null;
  try {
    await page.goto(url, { waitUntil: "load", timeout: 30000 });
  } catch (error) {
    navigationError = error instanceof Error ? error.message : String(error);
  }

  await page.waitForFunction(() => window.__BRAILLE_FIRST__?.verificationOk === true, { timeout: 10000 });
  const marker = await page.evaluate(() => window.__BRAILLE_FIRST__);
  await page.waitForFunction(
    () => {
      const current = window.__BRAILLE_FIRST__;
      return Boolean(current && current.firstContentfulPaintMs !== null && current.fontEffectiveAt !== null);
    },
    { timeout: 5000 },
  ).catch(() => {});
  const markerFinal = await page.evaluate(() => window.__BRAILLE_FIRST__);
  await page.screenshot({ path: join(SHOT_DIR, `${scenarioId}-first-correct.png`) });

  await page.waitForFunction(() => window.__BRAILLE_APP__?.getReady().ready === true, { timeout: 45000 });
  const ready = await page.evaluate(() => window.__BRAILLE_APP__.getReady());
  const pageBuild = await page.evaluate(() => window.__BRAILLE_APP__.getBuildInfo());
  await page.waitForTimeout(300);
  let resourceTiming = await page.evaluate(() =>
    performance.getEntriesByType("resource").map((entry) => ({
      name: entry.name,
      startTime: entry.startTime,
      requestStart: entry.requestStart,
      responseStart: entry.responseStart,
      responseEnd: entry.responseEnd,
      transferSize: entry.transferSize,
      encodedBodySize: entry.encodedBodySize,
      decodedBodySize: entry.decodedBodySize,
      initiatorType: entry.initiatorType,
      nextHopProtocol: entry.nextHopProtocol,
    })),
  );
  const initialNetwork = network.list();
  const initialLazyRecords = initialNetwork.filter((record) => record.url.includes("pagination-legend.svg"));
  const initialLazyBytes = initialLazyRecords.reduce((sum, record) => sum + (record.cdpEncodedBytes ?? record.contentLength ?? 0), 0);

  await page.click("#annotation-input", { timeout: 5000 }).catch(() => {});
  const imeAt = new Date().toISOString();
  const ime = await page.evaluate(async (sequenceRecord) => {
    return await window.__BRAILLE_APP__.runImeSequence(sequenceRecord);
  }, sequence);
  await page.waitForTimeout(500);
  await page.screenshot({ path: join(SHOT_DIR, `${scenarioId}-ime-final.png`) });
  const appCls = await page.evaluate(() => window.__BRAILLE_APP__.getCls());

  const legendLoad = await page.evaluate(() => window.__BRAILLE_APP__.loadPaginationLegend());
  await page.waitForFunction(
    () => {
      const image = document.querySelector("#pagination-legend-slot img");
      return Boolean(image && image.complete && image.naturalWidth > 0);
    },
    { timeout: 5000 },
  );
  await page.waitForTimeout(250);
  await page.screenshot({ path: join(SHOT_DIR, `${scenarioId}-pagination-legend.png`) });
  await page.locator("#legend-card").screenshot({ path: join(SHOT_DIR, `${scenarioId}-legend-card.png`) }).catch(() => {});

  resourceTiming = await page.evaluate(() =>
    performance.getEntriesByType("resource").map((entry) => ({
      name: entry.name,
      startTime: entry.startTime,
      requestStart: entry.requestStart,
      responseStart: entry.responseStart,
      responseEnd: entry.responseEnd,
      transferSize: entry.transferSize,
      encodedBodySize: entry.encodedBodySize,
      decodedBodySize: entry.decodedBodySize,
      initiatorType: entry.initiatorType,
      nextHopProtocol: entry.nextHopProtocol,
    })),
  );
  const finalNetwork = network.list();
  const domCounts = await page.evaluate(() => ({
    rows: document.querySelectorAll(".entry-row").length,
    dots: document.querySelectorAll(".dot").length,
    dotCells: document.querySelectorAll(".dot-cell").length,
    legendNaturalWidth: document.querySelector("#dot-legend-img")?.naturalWidth ?? 0,
    paginationNaturalWidth: document.querySelector("#pagination-legend-slot img")?.naturalWidth ?? 0,
    fontCheck: document.fonts.check('20px "BrailleProof"', "⠿"),
    cjkNoto: document.fonts.check('16px "Noto Sans SC"', "盲文排版点校"),
    cjkWenQuanYi: document.fonts.check('16px "WenQuanYi Micro Hei"', "盲文排版点校"),
    activeRowId: document.querySelector(".entry-row.is-active")?.getAttribute("data-row-id") ?? null,
    activeBadge: document.querySelector("#active-row-badge")?.textContent?.trim() ?? "",
    activeContent: (document.querySelector("#active-row-content")?.textContent ?? "").replace(/\s+/g, " ").trim().slice(0, 240),
    candidateState: document.querySelector("#candidate-strip")?.dataset.state ?? null,
  }));

  await context.close();
  await server.close();
  rmSync(profileDir, { recursive: true, force: true });

  const fontView = findResourceView(
    resourceTiming,
    finalNetwork,
    buildIdentity,
    { role: "braille-font", matcher: (url) => url.includes("/resources/fonts/braille-subset.woff2") },
  );
  const legendView = findResourceView(
    resourceTiming,
    finalNetwork,
    buildIdentity,
    { role: "dot-matrix-legend", matcher: (url) => url.includes("/resources/legend/dot-matrix-legend.svg") },
  );
  const paginationView = findResourceView(
    resourceTiming,
    finalNetwork,
    buildIdentity,
    { role: "pagination-legend-lazy", matcher: (url) => url.includes("/resources/legend/pagination-legend.svg") },
  );
  const criticalViews = [fontView, legendView];
  const criticalBytesTransfer = criticalViews.reduce((sum, view) => sum + (view.bytesTransfer ?? view.bytesCdp ?? view.declaredBytes ?? 0), 0);
  const criticalBytesCdp = criticalViews.reduce((sum, view) => sum + (view.bytesCdp ?? view.bytesTransfer ?? view.declaredBytes ?? 0), 0);
  const criticalDeclaredBytes = criticalViews.reduce((sum, view) => sum + (view.declaredBytes ?? 0), 0);

  const batchOnDisk = JSON.parse(readFileSync(join(ROOT, "public", config.batchPath), "utf8"));
  const baselineSignature = expectedSignature(batchOnDisk.initialEntries[0].cells);
  const sequenceById = new Map(sequence.sessions.map((session) => [session.id, session]));
  let previewCorrect = 0;
  const previewMismatches = [];
  for (const sessionObservation of ime.sessions) {
    const recorded = sequenceById.get(sessionObservation.sessionId);
    const expected = sessionObservation.kind === "cancel"
      ? baselineSignature
      : expectedSignature(recorded?.expectedCells ?? []);
    if (sessionObservation.previewSignature === expected) previewCorrect += 1;
    else previewMismatches.push({ sessionId: sessionObservation.sessionId, expected, actual: sessionObservation.previewSignature });
  }

  const responseStats = summarize(ime.sessions.map((session) => session.responseMs));
  const updateStats = summarize(ime.updateSamples.map((sample) => sample.eventToFrameMs));
  const commitSessions = ime.sessions.filter((session) => session.kind === "commit");
  const cancelSessions = ime.sessions.filter((session) => session.kind === "cancel");
  const commitStats = summarize(commitSessions.map((session) => session.responseMs));
  const cancelStats = summarize(cancelSessions.map((session) => session.responseMs));
  const overThresholdRatio = ime.totalSessions ? responseStats.over60 / ime.totalSessions : 1;
  const httpErrors = finalNetwork.filter((record) => record.failed || (typeof record.status === "number" && record.status >= 400));
  const consoleErrors = consoleMessages.filter((message) => message.type === "error");

  writeJsonl(join(RAW_DIR, `ime-events-${scenarioId}.jsonl`), ime.sessions);
  writeJsonl(join(RAW_DIR, `ime-update-samples-${scenarioId}.jsonl`), ime.updateSamples);
  writeJsonl(join(RAW_DIR, `server-requests-${scenarioId}.jsonl`), serverLogs);
  writeJsonl(join(RAW_DIR, `console-${scenarioId}.jsonl`), consoleMessages);
  writeJson(join(RAW_DIR, `network-${scenarioId}.json`), {
    navigationAt,
    url,
    navigationError,
    resourceTiming,
    networkRecords: finalNetwork,
    appCls,
  });

  const gates = [
    {
      id: "first-correct-dot <=2000ms",
      pass: Number(markerFinal.firstCorrectDotMs) <= LIMITS.firstCorrectMs,
      observed: markerFinal.firstCorrectDotMs,
      limit: LIMITS.firstCorrectMs,
      unit: "ms",
    },
    {
      id: "unstyled-window <=300ms",
      pass: markerFinal.unstyledWindowMs !== null && markerFinal.unstyledWindowMs <= LIMITS.unstyledWindowMs,
      observed: markerFinal.unstyledWindowMs,
      limit: LIMITS.unstyledWindowMs,
      unit: "ms",
    },
    {
      id: "first-screen font+legend bytes <=420KiB",
      pass: criticalBytesTransfer <= LIMITS.criticalBytes,
      observed: criticalBytesTransfer,
      limit: LIMITS.criticalBytes,
      unit: "bytes",
      extra: { criticalBytesCdp, criticalDeclaredBytes, criticalBytesKiB: Number((criticalBytesTransfer / 1024).toFixed(2)) },
    },
    {
      id: "pagination legend first-screen initiated bytes = 0",
      pass: initialLazyRecords.length === 0 && initialLazyBytes === 0,
      observed: { requests: initialLazyRecords.length, bytes: initialLazyBytes },
      limit: { requests: 0, bytes: 0 },
    },
    {
      id: "IME terminal response p95 <=60ms",
      pass: responseStats.p95 <= LIMITS.imeP95Ms,
      observed: responseStats.p95,
      limit: LIMITS.imeP95Ms,
      unit: "ms",
    },
    {
      id: "IME terminal max <=220ms",
      pass: responseStats.max <= LIMITS.imeMaxMs,
      observed: responseStats.max,
      limit: LIMITS.imeMaxMs,
      unit: "ms",
    },
    {
      id: "over-60ms session ratio <=3%",
      pass: overThresholdRatio <= LIMITS.overThresholdRatio,
      observed: Number(overThresholdRatio.toFixed(5)),
      limit: LIMITS.overThresholdRatio,
      unit: "ratio",
      extra: { over60: responseStats.over60, total: ime.totalSessions },
    },
    {
      id: "IME CLS total <=0.1",
      pass: ime.clsTotal <= LIMITS.clsTotal,
      observed: ime.clsTotal,
      limit: LIMITS.clsTotal,
      unit: "cls",
    },
    {
      id: "current row jump count = 0",
      pass: ime.rowJumpCount === LIMITS.rowJumps && ime.maxRowJumpPx <= 1,
      observed: { count: ime.rowJumpCount, maxPx: ime.maxRowJumpPx },
      limit: { count: 0, maxPx: 1 },
    },
    {
      id: "fallback IME p95 <=80ms",
      pass: responseStats.p95 <= LIMITS.fallbackImeP95Ms,
      observed: responseStats.p95,
      limit: LIMITS.fallbackImeP95Ms,
      unit: "ms",
    },
    {
      id: "batch fully rendered",
      pass: ready.ready && ready.renderedEntries === config.expectedEntries && domCounts.rows === config.expectedEntries,
      observed: { ready, domRows: domCounts.rows, expected: config.expectedEntries },
      limit: { renderedEntries: config.expectedEntries, domRows: config.expectedEntries },
    },
    {
      id: "current proofing row panel stays on E001 with details",
      pass: domCounts.activeRowId === "E001" && domCounts.activeBadge.includes("E001") && domCounts.activeContent.includes("E001"),
      observed: { activeRowId: domCounts.activeRowId, activeBadge: domCounts.activeBadge, activeContent: domCounts.activeContent },
      limit: { activeRowId: "E001", includes: "E001" },
    },
    {
      id: "first entry matrix self-verification",
      pass: Boolean(markerFinal.verificationOk && markerFinal.verifiedDots === 72),
      observed: { ok: markerFinal.verificationOk, verifiedDots: markerFinal.verifiedDots, mismatches: markerFinal.mismatches },
      limit: { ok: true, verifiedDots: 72 },
    },
    {
      id: "all IME preview signatures match recorded cells",
      pass: previewCorrect === ime.totalSessions && previewMismatches.length === 0,
      observed: { correct: previewCorrect, total: ime.totalSessions, mismatches: previewMismatches.slice(0, 10) },
      limit: { correct: ime.totalSessions },
    },
    {
      id: "no failed HTTP resources",
      pass: httpErrors.length === 0 && navigationError === null,
      observed: httpErrors.map((record) => ({ url: record.url, status: record.status, error: record.errorText })),
      limit: [],
    },
    {
      id: "no browser console errors",
      pass: consoleErrors.length === 0 && pageErrors.length === 0,
      observed: { consoleErrors, pageErrors },
      limit: [],
    },
    {
      id: "lazy pagination legend loaded only after expansion",
      pass: Boolean(paginationView.requested && legendLoad.complete && domCounts.paginationNaturalWidth === 560),
      observed: { legendLoad, pagination: paginationView.timing, domNaturalWidth: domCounts.paginationNaturalWidth },
      limit: { complete: true, naturalWidth: 560 },
    },
    {
      id: "Chinese CJK font available for sample and UI glyphs",
      pass: Boolean(domCounts.cjkNoto || domCounts.cjkWenQuanYi),
      observed: { cjkNoto: domCounts.cjkNoto, cjkWenQuanYi: domCounts.cjkWenQuanYi, fontConfig: fontConfigFile },
      limit: { cjkAvailable: true },
    },
  ];

  return {
    id: scenarioId,
    label: config.label,
    config: {
      batchPath: config.batchPath,
      expectedEntries: config.expectedEntries,
      downloadThroughputBytesPerSecond: config.downThroughput,
      uploadThroughputBytesPerSecond: config.upThroughput,
      latencyMs: config.latency,
      viewport: { width: 1440, height: 900 },
      deviceScaleFactor: 1,
      cacheDisabled: true,
      coldProfile: profileDir,
    },
    navigationAt,
    navigationError,
    browserVersion,
    chromiumPath,
    marker: markerFinal,
    ready,
    pageBuild,
    domCounts,
    resources: {
      criticalViews,
      paginationView,
      criticalBytesTransfer,
      criticalBytesCdp,
      criticalDeclaredBytes,
      criticalBytesKiB: Number((criticalBytesTransfer / 1024).toFixed(3)),
      initialLazyRequests: initialLazyRecords.length,
      initialLazyBytes,
    },
    ime: {
      ...ime,
      terminalStats: responseStats,
      updateFrameStats: updateStats,
      commitStats,
      cancelStats,
      overThresholdRatio: Number(overThresholdRatio.toFixed(5)),
      previewCorrect,
      previewMismatches: previewMismatches.slice(0, 20),
    },
    gates,
    passed: gates.every((gate) => gate.pass),
    artifacts: {
      eventsJsonl: `artifacts/raw/ime-events-${scenarioId}.jsonl`,
      updateSamplesJsonl: `artifacts/raw/ime-update-samples-${scenarioId}.jsonl`,
      networkJson: `artifacts/raw/network-${scenarioId}.json`,
      serverRequestsJsonl: `artifacts/raw/server-requests-${scenarioId}.jsonl`,
      consoleJsonl: `artifacts/raw/console-${scenarioId}.jsonl`,
      firstScreenshot: `artifacts/screenshots/${scenarioId}-first-correct.png`,
      imeScreenshot: `artifacts/screenshots/${scenarioId}-ime-final.png`,
      paginationScreenshot: `artifacts/screenshots/${scenarioId}-pagination-legend.png`,
      legendCardScreenshot: `artifacts/screenshots/${scenarioId}-legend-card.png`,
    },
  };
}

function renderMarkdown(report) {
  const lines = [];
  const shortUrl = (url) => (url ? url.replace(/^https?:\/\/[^/]+/, "") : "—");
  lines.push("# 盲文版面预览两档交付验收报告");
  lines.push("");
  lines.push(`- 生成时间：${report.generatedAt}`);
  lines.push(`- 总体裁定：**${report.passed ? "PASS · 两档可交付" : "FAIL · 不予交付"}**`);
  lines.push(`- Chromium：${report.environment.chromiumVersion} @ \`${report.environment.chromiumPath}\``);
  lines.push(`- Node：${report.environment.node} / ${report.environment.platform} ${report.environment.arch}`);
  lines.push(`- 当前构建：\`${report.buildIdentity.buildId}\``);
  lines.push(`- 样例指纹：\`${report.buildIdentity.sampleSha256.slice(0, 24)}\`；${report.buildIdentity.entryCount} 行 / ${report.buildIdentity.annotationCount} 注音`);
  lines.push(`- IME 序列：${report.buildIdentity.sequenceCounts.sessions} 会话（${report.buildIdentity.sequenceCounts.commit} 候选上屏 / ${report.buildIdentity.sequenceCounts.cancel} 取消）`);
  lines.push("");
  lines.push("## 主要指标");
  lines.push("");
  lines.push("| 轮次 | 首正确点阵 ms | 未样式化窗口 ms | 首屏字体+图例 KiB | IME p95 ms | IME max ms | >60ms 占比 | CLS | 行跳变 | 结论 |");
  lines.push("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |");
  for (const scenario of report.scenarios) {
    const m = scenario.marker;
    const i = scenario.ime.terminalStats;
    lines.push(
      `| ${scenario.label} | ${Number(m.firstCorrectDotMs).toFixed(1)} | ${m.unstyledWindowMs === null ? "待字体" : Number(m.unstyledWindowMs).toFixed(1)} | ${scenario.resources.criticalBytesKiB} | ${i.p95} | ${i.max} | ${(scenario.ime.overThresholdRatio * 100).toFixed(2)}% | ${scenario.ime.clsTotal} | ${scenario.ime.rowJumpCount} | ${scenario.passed ? "PASS" : "FAIL"} |`,
    );
  }
  lines.push("");
  lines.push("## 三倍 / 1 Mbps 对照增幅");
  lines.push("");
  lines.push(`- 首条目正确点阵时刻倍率：${report.comparisons.firstRatio.toFixed(3)}（上限 ${LIMITS.firstRatio}，允许增幅 55%）→ ${report.comparisons.firstPass ? "PASS" : "FAIL"}`);
  lines.push(`- IME 上屏延迟 p95 倍率：${report.comparisons.imeP95Ratio.toFixed(3)}（上限 ${LIMITS.imeRatio}，允许增幅 65%）→ ${report.comparisons.imePass ? "PASS" : "FAIL"}`);
  lines.push(`- 首屏字体与图例字节倍率：${report.comparisons.bytesRatio.toFixed(3)}（上限 ${LIMITS.bytesRatio}，允许增幅 40%）→ ${report.comparisons.bytesPass ? "PASS" : "FAIL"}`);
  lines.push("");
  lines.push("## 组合与取消阶段输出");
  lines.push("");
  lines.push("每会话一行写入 `artifacts/raw/ime-events-<scenario>.jsonl`；每次 compositionupdate 的帧延迟写入 `artifacts/raw/ime-update-samples-<scenario>.jsonl`。下表为主轮 `baseline-6m-240` 的分阶段汇总。");
  lines.push("");
  const primary = report.scenarios.find((item) => item.id === "baseline-6m-240");
  lines.push("| 阶段 | 会话数 | p50 ms | p95 ms | max ms | >60ms | 平均 CLS 增量 | 行跳变 |");
  lines.push("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |");
  const phaseRows = [
    {
      phase: "候选选择上屏",
      stats: primary.ime.commitStats,
      sessions: primary.ime.sessions.filter((session) => session.kind === "commit"),
    },
    {
      phase: "取消组合回退",
      stats: primary.ime.cancelStats,
      sessions: primary.ime.sessions.filter((session) => session.kind === "cancel"),
    },
    {
      phase: "全部终端画面更新",
      stats: primary.ime.terminalStats,
      sessions: primary.ime.sessions,
    },
  ];
  for (const row of phaseRows) {
    const { phase, stats, sessions } = row;
    const clsAvg = (sessions.reduce((sum, session) => sum + session.clsDelta, 0) / Math.max(1, sessions.length)).toFixed(6);
    const jumps = sessions.filter((session) => session.rowJumpPx > 1).length;
    lines.push(`| ${phase} | ${stats.count} | ${stats.p50} | ${stats.p95} | ${stats.max} | ${stats.over60} | ${clsAvg} | ${jumps} |`);
  }
  lines.push("");
  lines.push(`- 全部 compositionupdate 帧延迟样本：n=${primary.ime.updateFrameStats.count}，p95=${primary.ime.updateFrameStats.p95} ms，max=${primary.ime.updateFrameStats.max} ms。`);
  lines.push(`- 交互窗口 CLS：${primary.ime.clsTotal}（其中近期输入排除后 ${primary.ime.clsWithoutRecentInput}）；最大区域几何位移 ${primary.ime.maxRegionShiftPx} px；最大当前行/滚动位移 ${primary.ime.maxRowJumpPx} px。`);
  lines.push("");
  lines.push("## 字体与图例抵达时序归属");
  lines.push("");
  for (const scenario of report.scenarios) {
    lines.push(`### ${scenario.label}`);
    lines.push("");
    lines.push("| 资源 | 角色 | 声明字节 | 浏览器传输字节(RT) | CDP 字节 | requestStart | responseEnd | 发起方 |");
    lines.push("| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |");
    for (const view of [...scenario.resources.criticalViews, scenario.resources.paginationView]) {
      lines.push(
        `| \`${shortUrl(view.url)}\` | ${view.role} | ${view.declaredBytes ?? "—"} | ${view.bytesTransfer ?? "—"} | ${view.bytesCdp ?? "—"} | ${view.timing?.requestStart ?? "—"} | ${view.timing?.responseEnd ?? "—"} | ${view.timing?.initiatorType ?? view.cdp?.initiator ?? "—"} |`,
      );
    }
    const m = scenario.marker;
    const font = scenario.resources.criticalViews[0];
    const legend = scenario.resources.criticalViews[1];
    lines.push("");
    lines.push(`- FCP=${m.firstContentfulPaintMs ?? "—"} ms；首个正确点阵标记=${m.firstCorrectDotMs} ms；字体生效=${m.fontEffectiveAt ?? "—"} ms；未样式化窗口=${m.unstyledWindowMs === null ? "待观测" : `${m.unstyledWindowMs} ms`}。`);
    lines.push(`- 字体 responseEnd=${font.timing?.responseEnd ?? "—"} ms，相对 FCP ${font.timing && m.firstContentfulPaintMs !== null ? Number((font.timing.responseEnd - m.firstContentfulPaintMs).toFixed(1)) : "—"} ms；点阵图例 responseEnd=${legend.timing?.responseEnd ?? "—"} ms，相对首正确点阵 ${legend.timing ? Number((legend.timing.responseEnd - m.firstCorrectDotMs).toFixed(1)) : "—"} ms。`);
    lines.push(`- 分页图例首屏请求数=${scenario.resources.initialLazyRequests}，首屏字节=${scenario.resources.initialLazyBytes}；展开后请求字节=${scenario.resources.paginationView.bytesTransfer ?? scenario.resources.paginationView.bytesCdp ?? "—"}。`);
    lines.push("");
  }
  lines.push("## 归因结论");
  lines.push("");
  lines.push("缺字方框对应盲文字体资源（本工程为首屏 `braille-subset.woff2`；旧版完整字体或与 JS/数据争抢的字体请求）晚于含 U+2800 字符的首次绘制。当前实现用 `<link rel=preload>` 提前发起 3.7 KB 子集，CSS `@font-face font-display: swap`，而六点点阵由固定 CSS Grid 圆点独立绘制并逐点自检，因此字体迟到不会使首条目点阵不正确。");
  lines.push("");
  lines.push("整页重排并丢失当前点校行对应旧实现在 `document.fonts.ready`/字体加载完成后执行全量 `renderAll()`，并重置列表、滚动或选中行；点阵图例或多张贴图晚到后替换/插入节点也会挤动图例。当前 `src/main.ts` 先渲染首块并记录 `E001`，字体 Promise 只更新状态，不触发列表重建；`src/ime-controller.ts` 只切换固定 12 格矩阵的 `is-on` 类名，候选条与图例尺寸预留，分页图例仅在点击展开后加载。");
  lines.push("");
  lines.push("## 构建与复验");
  lines.push("");
  lines.push(`- 工程根：\`${report.buildIdentity.projectRoot}\``);
  lines.push(`- Git HEAD：\`${report.buildIdentity.gitHead ?? "unknown"}\`，工作区脏标记：${report.buildIdentity.gitDirty ? "是（含本次新增工程与证据）" : "否"}`);
  lines.push(`- ` + report.buildIdentity.resources.map((resource) => `\`${resource.path}\` ${resource.bytes}B/${resource.sha256.slice(0, 12)}`).join("；"));
  lines.push(`- ` + `dist/index.html SHA256=\`${report.buildIdentity.distIndexSha256}\`；引用产物 ${report.buildIdentity.referencedAssets.join(", ")}。`);
  lines.push("- 复验命令：`npm run build && npm run acceptance`；验收器为每轮启动独立本地静态服务与全新 Chromium profile，CDP 设定对应带宽/150 ms RTT 并禁用缓存。");
  lines.push("- 全部原始观测保留在 `artifacts/raw/`，截图在 `artifacts/screenshots/`；事件记录按固定 84 会话与至多 2000 条更新样本环形截断，异常条目增多不会使单次输出无限增长。");
  lines.push("");
  lines.push("## 门禁明细");
  lines.push("");
  for (const scenario of report.scenarios) {
    lines.push(`### ${scenario.label}`);
    for (const gate of scenario.gates) {
      lines.push(`- [${gate.pass ? "x" : " "}] ${gate.id}：observed=${typeof gate.observed === "object" ? JSON.stringify(gate.observed) : gate.observed} limit=${typeof gate.limit === "object" ? JSON.stringify(gate.limit) : gate.limit}${gate.unit ? ` ${gate.unit}` : ""}`);
    }
  }
  lines.push("");
  lines.push(`聚合门禁：${report.gates.map((gate) => `${gate.id}=${gate.pass ? "PASS" : "FAIL"}`).join("；")}`);
  lines.push("");
  return lines.join("\n");
}

async function main() {
  ensureFontConfig();
  if (process.env.ACCEPT_REPORT_ONLY === "1") {
    const report = JSON.parse(readFileSync(join(ARTIFACTS, "acceptance-report.json"), "utf8"));
    const markdown = renderMarkdown(report);
    writeFileSync(join(ARTIFACTS, "acceptance-report.md"), markdown, "utf8");
    writeFileSync(join(REPORT_DIR, "acceptance-summary.md"), markdown, "utf8");
    console.log("[acceptance] report-only regenerated artifacts/acceptance-report.md");
    return;
  }
  const sequence = JSON.parse(readFileSync(join(ROOT, "operations", "ime-sequences.json"), "utf8"));
  const buildIdentity = collectBuildIdentity(sequence);
  const scenarios = [];
  for (const config of SCENARIOS) {
    console.log(`[acceptance] running ${config.id} ...`);
    const scenario = await runScenario(config, buildIdentity, sequence);
    scenarios.push(scenario);
    console.log(
      `[acceptance] ${scenario.id} passed=${scenario.passed} first=${scenario.marker.firstCorrectDotMs}ms p95=${scenario.ime.terminalStats.p95}ms cls=${scenario.ime.clsTotal} bytes=${scenario.resources.criticalBytesTransfer}`,
    );
  }

  const primary = scenarios.find((scenario) => scenario.id === "baseline-6m-240");
  const baseOne = scenarios.find((scenario) => scenario.id === "base-1m-240");
  const stress = scenarios.find((scenario) => scenario.id === "scale3-1m-720");
  const firstRatio = stress.marker.firstCorrectDotMs / primary.marker.firstCorrectDotMs;
  const imeP95Ratio = stress.ime.terminalStats.p95 / primary.ime.terminalStats.p95;
  const bytesRatio = stress.resources.criticalBytesTransfer / primary.resources.criticalBytesTransfer;
  const comparisons = {
    firstRatio: Number(firstRatio.toFixed(4)),
    firstPass: firstRatio <= LIMITS.firstRatio,
    imeP95Ratio: Number(imeP95Ratio.toFixed(4)),
    imePass: imeP95Ratio <= LIMITS.imeRatio,
    bytesRatio: Number(bytesRatio.toFixed(4)),
    bytesPass: bytesRatio <= LIMITS.bytesRatio,
    baseOneAgainstPrimary: {
      firstRatio: Number((baseOne.marker.firstCorrectDotMs / primary.marker.firstCorrectDotMs).toFixed(4)),
      imeP95Ratio: Number((baseOne.ime.terminalStats.p95 / primary.ime.terminalStats.p95).toFixed(4)),
      bytesRatio: Number((baseOne.resources.criticalBytesTransfer / primary.resources.criticalBytesTransfer).toFixed(4)),
    },
  };

  const aggregateGates = [
    { id: "scale3-1m first ratio <=1.55", pass: comparisons.firstPass, observed: comparisons.firstRatio, limit: LIMITS.firstRatio },
    { id: "scale3-1m IME p95 ratio <=1.65", pass: comparisons.imePass, observed: comparisons.imeP95Ratio, limit: LIMITS.imeRatio },
    { id: "scale3-1m critical bytes ratio <=1.40", pass: comparisons.bytesPass, observed: comparisons.bytesRatio, limit: LIMITS.bytesRatio },
    { id: "all scenario gates pass", pass: scenarios.every((scenario) => scenario.passed), observed: scenarios.map((scenario) => ({ id: scenario.id, pass: scenario.passed })), limit: [] },
  ];

  const report = {
    schema: "gsb-braille-acceptance-report/v1",
    generatedAt: new Date().toISOString(),
    limits: LIMITS,
    environment: {
      node: process.version,
      platform: process.platform,
      arch: process.arch,
      chromiumPath: findChromium(),
      chromiumVersion: scenarios[0]?.browserVersion ?? null,
      networkEmulation: "Chromium CDP Network.emulateNetworkConditions; cache disabled; fresh profile per scenario",
    },
    buildIdentity,
    scenarios,
    comparisons,
    gates: aggregateGates,
    passed: aggregateGates.every((gate) => gate.pass),
  };
  writeJson(join(ARTIFACTS, "acceptance-report.json"), report);
  const markdown = renderMarkdown(report);
  writeFileSync(join(ARTIFACTS, "acceptance-report.md"), markdown, "utf8");
  writeFileSync(join(REPORT_DIR, "acceptance-summary.md"), markdown, "utf8");
  console.log(`[acceptance] report -> artifacts/acceptance-report.md`);
  console.log(`[acceptance] overall=${report.passed ? "PASS" : "FAIL"}`);
  if (!report.passed) {
    for (const scenario of scenarios) {
      for (const gate of scenario.gates.filter((item) => !item.pass)) {
        console.error(`[acceptance] FAIL ${scenario.id} ${gate.id}: ${JSON.stringify(gate.observed)}`);
      }
    }
    for (const gate of aggregateGates.filter((item) => !item.pass)) console.error(`[acceptance] FAIL ${gate.id}: ${JSON.stringify(gate.observed)}`);
    process.exit(1);
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
