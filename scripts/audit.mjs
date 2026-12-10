import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { createStaticServer } from "./serve.mjs";

const auditStart = performance.now();
const here = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(here, "..");
const ART = path.join(ROOT, "artifacts", "audit");
const WORK = path.join(ROOT, "work", "frames");
const MODE = process.env.AUDIT_MODE ?? "full";
const KEEP_FRAMES = process.env.KEEP_FRAMES === "1";

fs.rmSync(ART, { recursive: true, force: true });
fs.rmSync(WORK, { recursive: true, force: true });
for (const directory of ["screenshots", "visual", "contact-sheets", "scenarios"]) {
  fs.mkdirSync(path.join(ART, directory), { recursive: true });
}
fs.mkdirSync(WORK, { recursive: true });

const policy = JSON.parse(fs.readFileSync(path.join(ROOT, "policy/evaluation-policy.json"), "utf8"));
const catalog = JSON.parse(fs.readFileSync(path.join(ROOT, "data/menu-catalog.json"), "utf8"));
const buildManifest = JSON.parse(fs.readFileSync(path.join(ROOT, "dist/build-manifest.json"), "utf8"));
const assetManifest = JSON.parse(fs.readFileSync(path.join(ROOT, "artifacts/asset-manifest.json"), "utf8"));

const correspondencePath = path.join(ART, "session-correspondence.jsonl");
const resourceLedgerPath = path.join(ART, "resource-ledger.jsonl");
const networkLedgerPath = path.join(ART, "network-cdp.jsonl");
const decodeLedgerPath = path.join(ART, "decode-ledger.jsonl");

function appendJsonl(file, value) {
  fs.appendFileSync(file, `${JSON.stringify(value)}\n`, "utf8");
}

function writeJson(file, value) {
  fs.writeFileSync(file, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const round = (value, digits = 2) => Number(value.toFixed(digits));

function percentile(values, probability) {
  if (!values.length) return null;
  const sorted = [...values].sort((left, right) => left - right);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil(probability * sorted.length) - 1));
  return round(sorted[index], 2);
}

function directoryBytes(directory) {
  if (!fs.existsSync(directory)) return 0;
  let total = 0;
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const fullPath = path.join(directory, entry.name);
    if (entry.isDirectory()) total += directoryBytes(fullPath);
    else total += fs.statSync(fullPath).size;
  }
  return total;
}

function resolveChromePath() {
  const candidates = [
    process.env.CHROMIUM_PATH,
    "/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome",
    path.join(ROOT, "node_modules/playwright-core/.local-browsers/chromium-1255/chrome-linux64/chrome"),
  ].filter(Boolean);
  for (const candidate of candidates) if (fs.existsSync(candidate)) return candidate;
  const executable = chromium.executablePath();
  if (fs.existsSync(executable)) return executable;
  throw new Error("Real Chromium executable not found");
}

function resolveLibraryPath() {
  const candidates = [
    path.join(ROOT, "runtime/chromium-libs/usr/lib/x86_64-linux-gnu"),
    "/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu",
    "/home/liang/feedback/uid42a8691e-default-1250/runtime/chromium-libs/usr/lib/x86_64-linux-gnu",
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(path.join(candidate, "libnss3.so")) && fs.existsSync(path.join(candidate, "libnspr4.so"))) return candidate;
  }
  return "";
}

const chromePath = resolveChromePath();
const libraryPath = resolveLibraryPath();

async function launchBrowser() {
  return chromium.launch({
    executablePath: chromePath,
    headless: true,
    args: [
      "--no-sandbox",
      "--disable-dev-shm-usage",
      "--no-proxy-server",
      "--force-color-profile=srgb",
      "--disable-background-timer-throttling",
      "--disable-backgrounding-occluded-windows",
      "--disable-renderer-backgrounding",
    ],
    env: {
      ...process.env,
      HOME: "/home/liang",
      LD_LIBRARY_PATH: libraryPath,
      PLAYWRIGHT_BROWSERS_PATH: "/home/liang/.cache/ms-playwright",
    },
  });
}

const serverInfo = createStaticServer({
  root: path.join(ROOT, "dist"),
  logPath: path.join(ART, "server-requests.jsonl"),
});
await new Promise((resolve) => serverInfo.server.listen(0, "127.0.0.1", resolve));
const serverPort = serverInfo.server.address().port;
const baseUrl = `http://127.0.0.1:${serverPort}`;

const buildAttestation = {
  recordId: policy.buildRecordId,
  expectedBuildId: buildManifest.buildId,
  serverBuildId: serverInfo.buildId,
  buildManifestSha256: crypto.createHash("sha256").update(fs.readFileSync(path.join(ROOT, "dist/build-manifest.json"))).digest("hex"),
  catalogSha256: assetManifest.catalogSha256,
  browserPayloadSha256: assetManifest.payloadSha256,
  assetManifestSha256: crypto.createHash("sha256").update(fs.readFileSync(path.join(ROOT, "artifacts/asset-manifest.json"))).digest("hex"),
  chromePath,
  libraryPath,
  baseUrl,
  startedAt: new Date().toISOString(),
};
writeJson(path.join(ART, "build-attestation.json"), buildAttestation);

function parseTraceMetadata(traceEvents) {
  const threadNames = new Map();
  let rendererPid = null;
  for (const event of traceEvents) {
    if (event.name === "thread_name" && event.args?.name) threadNames.set(`${event.pid}:${event.tid}`, event.args.name);
    if (event.name === "process_name" && event.args?.name === "Renderer") rendererPid = event.pid;
  }
  let mainTid = null;
  for (const [key, name] of threadNames) {
    if (name === "CrRendererMain") {
      const [pid, tid] = key.split(":").map(Number);
      if (pid === rendererPid) {
        mainTid = tid;
        break;
      }
    }
  }
  let documentTraceTs = null;
  for (const event of traceEvents) {
    if (event.name === "ResourceSendRequest" && event.args?.data?.resourceType === "Document" && String(event.args.data.url ?? "").startsWith(baseUrl)) {
      documentTraceTs = event.ts;
      break;
    }
  }
  return { threadNames, rendererPid, mainTid, documentTraceTs };
}

function summarizeImageTrace(traceEvents, metadata, cutoffUs = null) {
  const rows = [];
  let allDecodeMs = 0;
  let mainDecodeMs = 0;
  let mainThumbPaintMs = 0;
  for (const event of traceEvents) {
    if (cutoffUs !== null && event.ts > cutoffUs) continue;
    const thread = metadata.threadNames.get(`${event.pid}:${event.tid}`) ?? "";
    if (event.name === "Decode Image") {
      const durationMs = (event.dur ?? 0) / 1000;
      allDecodeMs += durationMs;
      const isMain = event.tid === metadata.mainTid;
      if (isMain) mainDecodeMs += durationMs;
      rows.push({
        kind: "decode-image",
        traceTs: event.ts,
        traceRelativeMs: metadata.documentTraceTs == null ? null : round((event.ts - metadata.documentTraceTs) / 1000, 3),
        durationMs: round(durationMs, 3),
        pid: event.pid,
        tid: event.tid,
        thread,
        isMain,
        imageType: event.args?.imageType ?? null,
      });
    }
    if (event.name === "PaintImage" && event.tid === metadata.mainTid && String(event.args?.data?.nodeName ?? "").includes("IMG") && String(event.args?.data?.nodeName ?? "").includes("cup-thumb")) {
      const durationMs = (event.dur ?? 0) / 1000;
      mainThumbPaintMs += durationMs;
      rows.push({
        kind: "main-thumb-paint",
        traceTs: event.ts,
        traceRelativeMs: metadata.documentTraceTs == null ? null : round((event.ts - metadata.documentTraceTs) / 1000, 3),
        durationMs: round(durationMs, 3),
        pid: event.pid,
        tid: event.tid,
        thread,
        isMain: true,
        nodeName: event.args.data.nodeName,
      });
    }
  }
  return {
    allImageDecodeTraceMs: round(allDecodeMs, 3),
    mainThreadDecodeMs: round(mainDecodeMs, 3),
    mainThreadThumbPaintMs: round(mainThumbPaintMs, 3),
    mainThreadImageOccupancyMs: round(mainDecodeMs + mainThumbPaintMs, 3),
    rows,
  };
}

async function collectFirstDom(page) {
  return page.evaluate((viewport) => {
    const rectangle = (element) => {
      const box = element.getBoundingClientRect();
      return { x: box.x, y: box.y, width: box.width, height: box.height, top: box.top, left: box.left, right: box.right, bottom: box.bottom };
    };
    return [...document.querySelectorAll(".rec-card")].map((card) => {
      const image = card.querySelector(".cup-thumb");
      const priceValue = card.querySelector("[data-price-value]");
      const priceTag = card.querySelector("[data-price-tag]");
      const priceStyle = getComputedStyle(priceValue);
      const imageBox = rectangle(image);
      const cardBox = rectangle(card);
      return {
        id: card.dataset.drinkId,
        name: card.querySelector(".rec-name")?.textContent.trim() ?? "",
        price: priceValue?.textContent.trim() ?? "",
        priceText: priceTag?.textContent.replaceAll(/\s+/g, "").trim() ?? "",
        priceFontSizePx: Number.parseFloat(priceStyle.fontSize),
        priceFontWeight: priceStyle.fontWeight,
        imageRect: imageBox,
        priceRect: rectangle(priceTag),
        cardRect: cardBox,
        imageComplete: image.complete,
        naturalWidth: image.naturalWidth,
        currentSrc: image.currentSrc,
        visibleInViewport: cardBox.top >= 0 && cardBox.left >= 0 && cardBox.bottom <= viewport.height && cardBox.right <= viewport.width,
        imageDisplayWidth: imageBox.width,
        imageDisplayHeight: imageBox.height,
      };
    });
  }, { width: page.viewportSize()?.width ?? 1080, height: page.viewportSize()?.height ?? 1920 });
}

async function collectActiveCorrespondence(page, expectedId) {
  return page.evaluate((expected) => {
    const activeSlide = document.querySelector(".detail-slide.is-active");
    const image = activeSlide?.querySelector("img.detail-cup");
    const rectangle = (element) => {
      if (!element) return null;
      const box = element.getBoundingClientRect();
      return { x: box.x, y: box.y, width: box.width, height: box.height, top: box.top, left: box.left, right: box.right, bottom: box.bottom };
    };
    const ingredients = activeSlide?.querySelector(".ingredient-list")?.textContent?.replaceAll(/\s+/g, " ").trim() ?? "";
    return {
      expectedId: expected,
      activeSlideId: activeSlide?.dataset.drinkId ?? null,
      activeIndex: activeSlide ? Number(activeSlide.dataset.index) : null,
      imgBoundId: image?.dataset.boundId ?? null,
      imgTier: image?.dataset.tier ?? null,
      imgSrc: image?.currentSrc ?? null,
      imgComplete: image?.complete ?? false,
      naturalWidth: image?.naturalWidth ?? 0,
      price: activeSlide?.querySelector("[data-detail-price-value]")?.textContent.trim() ?? "",
      detailName: activeSlide?.querySelector(".detail-name")?.textContent.trim() ?? "",
      ingredientsLength: ingredients.length,
      ingredients,
      imageRect: rectangle(image),
      slideRect: rectangle(activeSlide),
    };
  }, expectedId);
}

async function waitForSwitchRecord(page, sequenceNumber) {
  await page.waitForFunction((expectedSequence) => {
    const record = window.__teaKiosk?.lastSwitch;
    return Boolean(record && record.seq === expectedSequence && record.status !== "pending");
  }, sequenceNumber, { timeout: 5000 });
  return page.evaluate((sequence) => window.__teaKiosk.switches.find((record) => record.seq === sequence) ?? null, sequenceNumber);
}

async function performSwitchSession(page, options) {
  const { scale, sequence, scenarioId, onRow } = options;
  const orderIds = catalog.scales[scale].orderIds;
  await page.evaluate(() => window.__teaKiosk.beginFrameWindow());
  await page.locator('.rec-card [data-open-detail]').first().click({ timeout: 5000 });
  const openRecord = await waitForSwitchRecord(page, 1);
  if (!openRecord || openRecord.status !== "ready") throw new Error(`open detail failed: ${JSON.stringify(openRecord)}`);

  const rows = [];
  for (let index = 0; index < sequence.length; index += 1) {
    const requestedDirection = sequence[index];
    const direction = requestedDirection === "left" || requestedDirection === "prev" ? "prev" : "next";
    const sequenceNumber = index + 2;
    const button = page.locator(direction === "next" ? "[data-next]" : "[data-prev]").first();
    let record = null;
    try {
      await button.click({ timeout: 3000 });
      record = await waitForSwitchRecord(page, sequenceNumber);
    } catch (error) {
      console.warn(`[audit] switch ${sequenceNumber} click/wait failed: ${error instanceof Error ? error.message : String(error)}`);
      record = await page.evaluate((sequence) => window.__teaKiosk.switches.find((item) => item.seq === sequence) ?? null, sequenceNumber).catch(() => null);
      if (!record) {
        record = { seq: sequenceNumber, direction, fromIndex: index === 0 ? 0 : index - 1, toIndex: index + 1, toId: orderIds[Math.min(orderIds.length - 1, index + 1)], status: "error", readableMs: null, error: error instanceof Error ? error.message : String(error) };
      }
    }
    if (!record) throw new Error(`missing switch record ${sequenceNumber}`);
    const expectedId = orderIds[record.toIndex];
    const actual = await collectActiveCorrespondence(page, expectedId);
    const drink = catalog.drinks.find((item) => item.id === expectedId);
    const parity = {
      slideId: actual.activeSlideId === expectedId,
      imageBinding: actual.imgBoundId === expectedId,
      imageLoaded: actual.imgComplete && actual.naturalWidth > 0,
      price: actual.price === String(drink.priceFen / 100),
      name: actual.detailName === drink.name,
      ingredients: drink.ingredients.every((ingredient) => actual.ingredients.includes(ingredient)),
      readable: typeof record.readableMs === "number" && record.readableMs <= policy.limits.switchReadableMs,
      recordReady: record.status === "ready",
    };
    const row = {
      scenario: scenarioId,
      scale,
      sequence: sequenceNumber,
      actionIndex: index,
      direction,
      requestedDirection,
      fromIndex: record.fromIndex,
      toIndex: record.toIndex,
      fromId: record.fromId,
      toId: record.toId,
      expectedToId: expectedId,
      clickStartRelativeModuleMs: record.clickStartMs,
      readyRelativeModuleMs: record.readyMs,
      readableMs: record.readableMs,
      recordStatus: record.status,
      runnerError: record.error ?? null,
      actual,
      parity,
      mismatch: record.status !== "ready" || !Object.values(parity).every(Boolean),
      observedAt: new Date().toISOString(),
    };
    rows.push(row);
    appendJsonl(correspondencePath, row);
    if (onRow) await onRow(row);
  }
  const frameSamples = await page.evaluate(() => window.__teaKiosk.endFrameWindow());
  return { openRecord, rows, frameIntervals: frameSamples.map((sample) => sample.dt) };
}

async function runScenario(plan) {
  const { id, scale, network, viewport, sequence } = plan;
  const scenarioDir = path.join(WORK, id);
  fs.mkdirSync(scenarioDir, { recursive: true });
  const startedAt = new Date().toISOString();
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    deviceScaleFactor: viewport.deviceScaleFactor ?? 1,
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    colorScheme: "light",
  });
  await context.route("**/*", (route) => {
    const requestUrl = new URL(route.request().url());
    if (requestUrl.host === `127.0.0.1:${serverPort}` || requestUrl.host === `localhost:${serverPort}` || requestUrl.protocol === "data:") {
      return route.continue();
    }
    return route.abort();
  });
  const page = await context.newPage();
  const pageErrors = [];
  const consoleErrors = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(message.text());
  });

  const cdp = await context.newCDPSession(page);
  const networkRecords = new Map();
  const traceEvents = [];
  cdp.on("Network.requestWillBeSent", (event) => {
    const record = networkRecords.get(event.requestId) ?? { requestId: event.requestId };
    Object.assign(record, {
      url: event.request.url,
      method: event.request.method,
      resourceType: event.type,
      initiatorType: event.initiator?.type ?? null,
      requestTimestamp: event.timestamp,
    });
    networkRecords.set(event.requestId, record);
  });
  cdp.on("Network.responseReceived", (event) => {
    const record = networkRecords.get(event.requestId) ?? { requestId: event.requestId };
    record.status = event.response.status;
    record.mimeType = event.response.mimeType;
    record.encodedDataLength = event.response.encodedDataLength;
    record.responseTimestamp = event.timestamp;
    record.responseHeaders = event.response.headers;
    networkRecords.set(event.requestId, record);
  });
  cdp.on("Network.loadingFinished", (event) => {
    const record = networkRecords.get(event.requestId) ?? { requestId: event.requestId };
    record.finishedTimestamp = event.timestamp;
    record.encodedDataLength = event.encodedDataLength ?? record.encodedDataLength;
    networkRecords.set(event.requestId, record);
  });
  cdp.on("Network.loadingFailed", (event) => {
    const record = networkRecords.get(event.requestId) ?? { requestId: event.requestId };
    record.failed = true;
    record.errorText = event.errorText;
    networkRecords.set(event.requestId, record);
  });
  cdp.on("Tracing.dataCollected", (event) => traceEvents.push(...(event.value ?? [])));
  const tracingComplete = new Promise((resolve) => cdp.on("Tracing.tracingComplete", resolve));

  await cdp.send("Network.enable");
  await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: network.latencyMs,
    downloadThroughput: network.downloadBytesPerSecond,
    uploadThroughput: network.uploadBytesPerSecond,
  });
  await cdp.send("Tracing.start", {
    categories: "devtools.timeline,disabled-by-default-devtools.timeline,loading,net,blink",
    options: "record-as-much-as-possible",
  });

  const frameMeta = [];
  let capturingFrames = true;
  const frameCapturePromise = (async () => {
    let sequenceNumber = 0;
    while (capturingFrames) {
      const before = performance.now() - auditStart;
      const frameFile = path.join(scenarioDir, `frame-${String(sequenceNumber).padStart(4, "0")}.jpg`);
      try {
        const buffer = await page.screenshot({ type: "jpeg", quality: 52, fullPage: false });
        fs.writeFileSync(frameFile, buffer);
      } catch (error) {
        frameMeta.push({ seq: sequenceNumber, error: String(error) });
      }
      const after = performance.now() - auditStart;
      if (fs.existsSync(frameFile)) frameMeta.push({ seq: sequenceNumber, file: frameFile, nodeBeforeMs: round(before, 2), nodeAfterMs: round(after, 2) });
      sequenceNumber += 1;
      await sleep(35);
    }
  })();

  const url = `${baseUrl}/?scale=${scale}&scenario=${id}&network=${network.id}&viewport=${viewport.id}&build=${buildManifest.buildId}`;
  const navNodeMs = performance.now() - auditStart;
  await page.goto(url, { waitUntil: "commit", timeout: 15000 });
  await page.waitForFunction(() => Boolean(window.__teaKiosk && window.__teaKiosk.getSession().firstScreenReadyMs != null), null, { timeout: 15000 });
  await sleep(260);
  capturingFrames = false;
  await frameCapturePromise;

  const framesMetaPath = path.join(ART, "visual", `${id}-frames-meta.json`);
  writeJson(framesMetaPath, { scenario: id, navNodeMs: round(navNodeMs, 2), viewport, network, frames: frameMeta.filter((frame) => frame.file) });

  const firstResources = await page.evaluate(() => performance.getEntriesByType("resource").map((entry) => ({
    name: entry.name,
    initiatorType: entry.initiatorType,
    startTime: entry.startTime,
    responseEnd: entry.responseEnd,
    transferSize: entry.transferSize,
    encodedBodySize: entry.encodedBodySize,
    decodedBodySize: entry.decodedBodySize,
  })));
  const firstSession = await page.evaluate(() => window.__teaKiosk.getSession());
  const firstDom = await collectFirstDom(page);
  const expectedRecommendedIds = catalog.scales[scale].recommendedIds;
  const expectedDrinks = expectedRecommendedIds.map((drinkId) => catalog.drinks.find((drink) => drink.id === drinkId));
  const firstParityMismatches = [];
  expectedDrinks.forEach((drink, index) => {
    const actual = firstDom[index];
    const expectedPriceText = `¥${String(drink.priceFen / 100)}`;
    if (!actual || actual.id !== drink.id || actual.name !== drink.name || actual.price !== String(drink.priceFen / 100) || actual.priceText !== expectedPriceText || !actual.visibleInViewport || actual.priceFontSizePx < 30 || actual.imageDisplayWidth < 120) {
      firstParityMismatches.push({ expected: drink, actual });
    }
  });

  const layoutPath = path.join(ART, "visual", `${id}-layout.json`);
  writeJson(layoutPath, {
    scenario: id,
    cards: expectedRecommendedIds.map((drinkId, index) => {
      const dom = firstDom.find((item) => item.id === drinkId) ?? firstDom[index];
      return {
        id: drinkId,
        assetPath: path.join(ROOT, "public", "assets", "drinks", drinkId, "thumb.webp"),
        expectedPrice: String(catalog.drinks.find((drink) => drink.id === drinkId).priceFen / 100),
        imageRect: dom.imageRect,
        priceRect: dom.priceRect,
      };
    }),
  });
  const visualOutputPath = path.join(ART, "visual", `${id}.json`);
  const analyzerOutput = execFileSync("python3", [
    path.join(ROOT, "scripts/analyze_frames.py"),
    "--frames-meta", framesMetaPath,
    "--layout", layoutPath,
    "--output", visualOutputPath,
    "--contact-sheet", path.join(ART, "contact-sheets", `${id}.jpg`),
    "--key-frame-dir", path.join(ART, "screenshots"),
  ], { encoding: "utf8", maxBuffer: 4 * 1024 * 1024 });
  const visual = JSON.parse(fs.readFileSync(visualOutputPath, "utf8"));
  const firstScreenshot = path.join(ART, "screenshots", `${id}-first.jpg`);
  await page.screenshot({ path: firstScreenshot, type: "jpeg", quality: 86, fullPage: false });

  const firstImageResources = firstResources.filter((resource) => resource.initiatorType === "img");
  const firstImageBytes = firstImageResources.reduce((sum, resource) => sum + (resource.encodedBodySize || 0), 0);
  const visibleThumbIds = new Set(expectedRecommendedIds);
  const visibleThumbBytes = firstImageResources.filter((resource) => {
    const pathname = new URL(resource.name).pathname;
    return [...visibleThumbIds].some((id) => pathname.includes(`/drinks/${id}/thumb.webp`));
  }).reduce((sum, resource) => sum + (resource.encodedBodySize || 0), 0);
  const nonVisibleImageBytes = firstImageBytes - visibleThumbBytes;
  const largestFirstImage = expectedRecommendedIds.map((id) => assetManifest.files.find((file) => file.kind === "image" && file.drinkId === id && file.tier === "thumb")).sort((a, b) => b.bytes - a.bytes)[0];
  const firstImageTelemetry = firstSession.imageTelemetry.filter((item) => visibleThumbIds.has(item.drinkId) && item.tier === "thumb");
  const largestDecodeEndMs = Math.max(...firstImageTelemetry.map((item) => item.decodeEndMs ?? 0));
  const firstReadyAbsolutePageMs = firstSession.appStartMs + (firstSession.firstScreenReadyMs ?? 0);
  let traceMetadata = null;
  let firstTraceSummary = null;

  const interaction = await performSwitchSession(page, { scale, sequence, scenarioId: id });
  const frameIntervals = interaction.frameIntervals.filter((value) => Number.isFinite(value) && value > 0 && value < 1000);
  const frameHistogram = new Map();
  for (const interval of frameIntervals) {
    const bucket = Math.round(interval);
    frameHistogram.set(bucket, (frameHistogram.get(bucket) ?? 0) + 1);
  }
  appendJsonl(path.join(ART, "frame-intervals.jsonl"), { scenario: id, scale, intervals: frameIntervals });
  const switchReadableMs = interaction.rows.map((row) => row.readableMs);
  const switchParityMismatches = interaction.rows.filter((row) => row.mismatch);
  const detailScreenshot = path.join(ART, "screenshots", `${id}-detail-final.jpg`);
  await page.screenshot({ path: detailScreenshot, type: "jpeg", quality: 84, fullPage: false });

  const finalResources = await page.evaluate(() => performance.getEntriesByType("resource").map((entry) => ({
    name: entry.name,
    initiatorType: entry.initiatorType,
    startTime: entry.startTime,
    responseEnd: entry.responseEnd,
    transferSize: entry.transferSize,
    encodedBodySize: entry.encodedBodySize,
    decodedBodySize: entry.decodedBodySize,
  })));
  const finalSession = await page.evaluate(() => window.__teaKiosk.getSession());

  await cdp.send("Tracing.end").catch(() => {});
  await Promise.race([tracingComplete, sleep(1200)]);
  traceMetadata = parseTraceMetadata(traceEvents);
  const firstCutoffUs = traceMetadata.documentTraceTs == null ? null : traceMetadata.documentTraceTs + firstReadyAbsolutePageMs * 1000;
  firstTraceSummary = summarizeImageTrace(traceEvents, traceMetadata, firstCutoffUs);
  const fullTraceSummary = summarizeImageTrace(traceEvents, traceMetadata);
  for (const row of fullTraceSummary.rows) appendJsonl(decodeLedgerPath, { scenario: id, scale, phase: "full-session", ...row });
  for (const record of networkRecords.values()) appendJsonl(networkLedgerPath, { scenario: id, scale, ...record, responseHeaders: undefined });
  for (const resource of finalResources) {
    const pathname = new URL(resource.name).pathname;
    const appImage = finalSession.imageTelemetry.find((item) => pathname === new URL(item.url, baseUrl).pathname || resource.name.startsWith(item.url));
    appendJsonl(resourceLedgerPath, {
      scenario: id,
      scale,
      pathname,
      kind: resource.initiatorType === "img" ? "image" : resource.initiatorType === "css" ? "css" : resource.initiatorType === "link" ? "font-or-link" : resource.initiatorType,
      startTimeMs: round(resource.startTime, 2),
      responseEndMs: round(resource.responseEnd, 2),
      encodedBodyBytes: resource.encodedBodySize,
      transferBytes: resource.transferSize,
      decodedBodyBytes: resource.decodedBodySize,
      drinkId: appImage?.drinkId ?? null,
      imageTier: appImage?.tier ?? null,
      appDecodeMs: appImage?.decodeMs ?? null,
      appPaintMs: appImage?.paintMs ?? null,
      boundId: appImage?.boundId ?? null,
    });
  }

  const beforeImageUrls = new Set(firstResources.filter((r) => r.initiatorType === "img").map((r) => new URL(r.name).pathname));
  const newImageRequests = finalResources.filter((resource) => resource.initiatorType === "img" && !beforeImageUrls.has(new URL(resource.name).pathname));
  const cdpSwitchImageRequests = [...networkRecords.values()].filter((record) => record.resourceType === "Image" && /\/assets\/drinks\/[^/]+\/(card|hero)\.webp(?:\?|$)/.test(String(record.url)));

  await context.close();

  const result = {
    id,
    startedAt,
    completedAt: new Date().toISOString(),
    scale,
    network: { id: network.id, label: network.label, latencyMs: network.latencyMs, downloadBytesPerSecond: network.downloadBytesPerSecond, uploadBytesPerSecond: network.uploadBytesPerSecond, firstVisibleLimitMs: network.firstVisibleLimitMs },
    viewport,
    url,
    analyzerStdout: analyzerOutput.trim(),
    firstScreen: {
      expectedIds: expectedRecommendedIds,
      actualCount: firstDom.length,
      parityMismatches: firstParityMismatches,
      domCards: firstDom,
      visual: {
        detected: visual.detected,
        allCardsVisibleMs: visual.allCardsVisibleMs,
        maxImageFirstVisibleMs: visual.maxImageFirstVisibleMs,
        maxPriceFirstVisibleMs: visual.maxPriceFirstVisibleMs,
        cards: Object.fromEntries(Object.entries(visual.cards).map(([id, card]) => [id, { imageFirstVisible: card.imageFirstVisible, priceFirstVisible: card.priceFirstVisible, cardVisibleMs: card.cardVisibleMs }])),
        contactSheet: visual.contactSheet,
        keyFrame: visual.keyFrame,
      },
      bytes: {
        firstImageResourceBytes: firstImageBytes,
        firstImageKiB: round(firstImageBytes / 1024, 2),
        visibleThumbBytes,
        visibleThumbKiB: round(visibleThumbBytes / 1024, 2),
        nonVisibleImageBytes,
        nonVisibleImageRatio: firstImageBytes ? round(nonVisibleImageBytes / firstImageBytes, 4) : 0,
        largestFirstImage: { id: largestFirstImage.drinkId, tier: largestFirstImage.tier, bytes: largestFirstImage.bytes, kiB: round(largestFirstImage.bytes / 1024, 2) },
        largestDecodeEndAbsolutePageMs: round(largestDecodeEndMs, 2),
      },
      decode: firstTraceSummary,
      elementPaint: firstSession.elementEntries.filter((entry) => entry.identifier?.startsWith("tea-thumb-") || entry.identifier?.startsWith("price-")),
      appFirstScreenReadyRelativeModuleMs: firstSession.firstScreenReadyMs,
      appStartAbsolutePageMs: firstSession.appStartMs,
      fontReadyRelativeModuleMs: firstSession.fontReadyMs,
      buildBadge: firstSession.buildId,
    },
    interaction: {
      plannedSwitchCount: sequence.length,
      completedSwitchCount: interaction.rows.length,
      switchReadableMs,
      maxReadableMs: Math.max(...switchReadableMs.filter((value) => typeof value === "number")),
      p95ReadableMs: percentile(switchReadableMs.filter((value) => typeof value === "number"), 0.95),
      frameSampleCount: frameIntervals.length,
      frameIntervalP95Ms: percentile(frameIntervals, 0.95),
      frameIntervalMaxMs: round(Math.max(...frameIntervals), 2),
      frameHistogram: Object.fromEntries([...frameHistogram.entries()].sort((a, b) => a[0] - b[0])),
      framesOver40Ms: frameIntervals.filter((value) => value > policy.limits.frameIntervalP95Ms).length,
      newImageRequestCountResourceTiming: newImageRequests.length,
      newImageRequestCountCdp: cdpSwitchImageRequests.length,
      newImageUrls: newImageRequests.map((resource) => new URL(resource.name).pathname),
      parityMismatchCount: switchParityMismatches.length,
      mismatchRows: switchParityMismatches.map((row) => ({ sequence: row.sequence, toId: row.toId, parity: row.parity, actual: row.actual })),
      correspondencePath,
    },
    errors: { pageErrors, consoleErrors },
    screenshots: { first: firstScreenshot, detailFinal: detailScreenshot, contactSheet: path.join(ART, "contact-sheets", `${id}.jpg`), visualKey: visual.keyFrame },
    traceSummaryFull: { allImageDecodeTraceMs: fullTraceSummary.allImageDecodeTraceMs, mainThreadImageOccupancyMs: fullTraceSummary.mainThreadImageOccupancyMs },
  };
  writeJson(path.join(ART, "scenarios", `${id}.json`), result);
  return result;
}

function sampleRssTree(rootPid) {
  const rssPages = new Map();
  const parent = new Map();
  for (const entry of fs.readdirSync("/proc")) {
    if (!/^\d+$/.test(entry)) continue;
    try {
      const stat = fs.readFileSync(`/proc/${entry}/stat`, "utf8");
      const closing = stat.lastIndexOf(")");
      const rest = stat.slice(closing + 2).split(" ");
      parent.set(Number(entry), Number(rest[1]));
      rssPages.set(Number(entry), Number(rest[21] ?? 0));
    } catch {
      // Process exited while sampling.
    }
  }
  const children = new Map();
  for (const [pid, ppid] of parent) {
    if (!children.has(ppid)) children.set(ppid, []);
    children.get(ppid).push(pid);
  }
  let totalPages = 0;
  const visited = new Set();
  const stack = [rootPid];
  while (stack.length) {
    const pid = stack.pop();
    if (visited.has(pid)) continue;
    visited.add(pid);
    totalPages += rssPages.get(pid) ?? 0;
    for (const child of children.get(pid) ?? []) stack.push(child);
  }
  return totalPages * 4096;
}

function findChromiumRootPid() {
  const matches = [];
  for (const entry of fs.readdirSync("/proc")) {
    if (!/^\d+$/.test(entry)) continue;
    try {
      const commandLine = fs.readFileSync(`/proc/${entry}/cmdline`, "utf8").replaceAll("\0", " ");
      if (commandLine.includes(chromePath) && commandLine.includes("--remote-debugging-pipe") && !commandLine.includes(" --type=")) {
        matches.push(Number(entry));
      }
    } catch {
      // Process exited while scanning /proc.
    }
  }
  return matches.sort((left, right) => left - right)[0] ?? 0;
}

async function runMemoryBenchmark(scale) {
  const browser = await launchBrowser();
  const version = await browser.version();
  const rootPid = findChromiumRootPid();
  const samples = [];
  const sampler = setInterval(() => {
    if (rootPid) samples.push({ atMs: round(performance.now() - auditStart, 1), rssMiB: round(sampleRssTree(rootPid) / 1024 / 1024, 2) });
  }, 100);
  const context = await browser.newContext({ viewport: policy.viewports[0], deviceScaleFactor: 1, locale: "zh-CN", timezoneId: "Asia/Shanghai" });
  const page = await context.newPage();
  const sequence = scale === "triple" ? Array.from({ length: 35 }, () => "next").concat(Array.from({ length: 35 }, () => "prev")) : policy.switchSequenceBase;
  await page.goto(`${baseUrl}/?scale=${scale}&memory=1`, { waitUntil: "commit", timeout: 15000 });
  await page.waitForFunction(() => Boolean(window.__teaKiosk && window.__teaKiosk.getSession().firstScreenReadyMs != null), null, { timeout: 15000 });
  await sleep(300);
  const session = await performSwitchSession(page, { scale, sequence, scenarioId: `memory-${scale}-rss` });
  await sleep(600);
  clearInterval(sampler);
  const memoryResources = await page.evaluate(() => performance.getEntriesByType("resource").map((entry) => ({
    name: entry.name,
    initiatorType: entry.initiatorType,
    startTime: entry.startTime,
    responseEnd: entry.responseEnd,
    transferSize: entry.transferSize,
    encodedBodySize: entry.encodedBodySize,
    decodedBodySize: entry.decodedBodySize,
  })));
  const memorySession = await page.evaluate(() => window.__teaKiosk.getSession());
  for (const resource of memoryResources) {
    const pathname = new URL(resource.name).pathname;
    const appImage = memorySession.imageTelemetry.find((item) => pathname === new URL(item.url, baseUrl).pathname || resource.name.startsWith(item.url));
    appendJsonl(resourceLedgerPath, {
      scenario: `memory-${scale}-rss`,
      scale,
      pathname,
      kind: resource.initiatorType === "img" ? "image" : resource.initiatorType === "css" ? "css" : resource.initiatorType === "link" ? "font-or-link" : resource.initiatorType,
      startTimeMs: round(resource.startTime, 2),
      responseEndMs: round(resource.responseEnd, 2),
      encodedBodyBytes: resource.encodedBodySize,
      transferBytes: resource.transferSize,
      decodedBodyBytes: resource.decodedBodySize,
      drinkId: appImage?.drinkId ?? null,
      imageTier: appImage?.tier ?? null,
      appDecodeMs: appImage?.decodeMs ?? null,
      appPaintMs: appImage?.paintMs ?? null,
      boundId: appImage?.boundId ?? null,
    });
  }
  const peakRssMiB = Math.max(...samples.map((sample) => sample.rssMiB));
  const memoryReadable = session.rows.map((row) => row.readableMs).filter((value) => typeof value === "number");
  const maxReadableMs = memoryReadable.length ? Math.max(...memoryReadable) : null;
  const mismatchRows = session.rows.filter((row) => row.mismatch);
  const summary = {
    scale,
    chromeVersion: version,
    rootPid,
    sampleCount: samples.length,
    peakRssMiB: round(peakRssMiB, 2),
    firstSampleRssMiB: samples[0]?.rssMiB ?? null,
    lastSampleRssMiB: samples.at(-1)?.rssMiB ?? null,
    switchCount: session.rows.length,
    maxReadableMs: round(maxReadableMs, 2),
    p95ReadableMs: percentile(session.rows.map((row) => row.readableMs), 0.95),
    mismatchCount: mismatchRows.length,
    samples: samples.filter((_, index) => index % 5 === 0),
    correspondenceRows: session.rows.map((row) => ({ ...row, scenario: `memory-${scale}-rss` })),
  };
  await context.close();
  await browser.close();
  return summary;
}

const browser = await launchBrowser();
const chromeVersion = await browser.version();
const plan = [];
if (MODE === "smoke") {
  plan.push({ id: "smoke-broadband-portrait", scale: "base", network: policy.networks[0], viewport: policy.viewports[0], sequence: policy.switchSequenceBase.slice(0, 3) });
} else {
  for (const network of policy.networks) {
    for (const viewport of policy.viewports) {
      plan.push({ id: `${network.id}__${viewport.id}`, scale: "base", network, viewport, sequence: policy.switchSequenceBase });
    }
  }
  plan.push({ id: "triple-broadband-portrait", scale: "triple", network: policy.networks[0], viewport: policy.viewports[0], sequence: policy.switchSequenceTriple });
  plan.push({ id: "triple-weak-tablet", scale: "triple", network: policy.networks[2], viewport: policy.viewports[1], sequence: policy.switchSequenceTriple });
}

const scenarios = [];
for (const item of plan) {
  console.log(`[audit] ${item.id} start`);
  const result = await runScenario(item);
  scenarios.push(result);
  console.log(`[audit] ${item.id} visible=${result.firstScreen.visual.allCardsVisibleMs}ms bytes=${result.firstScreen.bytes.firstImageKiB}KiB decodeMain=${result.firstScreen.decode.mainThreadImageOccupancyMs}ms switchMax=${result.interaction.maxReadableMs}ms p95Frame=${result.interaction.frameIntervalP95Ms} mismatches=${result.interaction.parityMismatchCount + result.firstScreen.parityMismatches.length}`);
}
await browser.close();

let memory = null;
if (MODE === "full") {
  console.log("[audit] memory baseline");
  const memoryBase = await runMemoryBenchmark("base");
  console.log(`[audit] memory base peak=${memoryBase.peakRssMiB}MiB mismatches=${memoryBase.mismatchCount}`);
  console.log("[audit] memory triple");
  const memoryTriple = await runMemoryBenchmark("triple");
  console.log(`[audit] memory triple peak=${memoryTriple.peakRssMiB}MiB mismatches=${memoryTriple.mismatchCount}`);
  memory = {
    base: memoryBase,
    triple: memoryTriple,
    rssGrowthRatio: round(memoryTriple.peakRssMiB / memoryBase.peakRssMiB, 4),
    growthPercent: round((memoryTriple.peakRssMiB / memoryBase.peakRssMiB - 1) * 100, 2),
  };
  writeJson(path.join(ART, "memory.json"), memory);
}

serverInfo.server.close();
if (!KEEP_FRAMES) fs.rmSync(WORK, { recursive: true, force: true });
const evidenceBytes = directoryBytes(ART);
const results = {
  schema: "tea-kiosk-browser-audit-results-v1",
  mode: MODE,
  startedAt: buildAttestation.startedAt,
  completedAt: new Date().toISOString(),
  environment: { node: process.version, platform: process.platform, arch: process.arch, chromePath, chromeVersion, libraryPath, baseUrl },
  policy,
  build: buildManifest,
  buildAttestation,
  scenarios,
  memory,
  ledgerFiles: { correspondence: correspondencePath, resources: resourceLedgerPath, network: networkLedgerPath, decode: decodeLedgerPath, serverRequests: path.join(ART, "server-requests.jsonl") },
  evidenceBytes,
  evidenceMiB: round(evidenceBytes / 1024 / 1024, 3),
  evidenceCapBytes: policy.limits.evidenceTotalBytes,
};
writeJson(path.join(ART, "results.json"), results);
writeJson(path.join(ROOT, "artifacts", "audit-results.json"), results);
console.log(`[audit] complete: ${scenarios.length} scenarios, evidence ${results.evidenceMiB} MiB / ${policy.limits.evidenceTotalBytes / 1024 / 1024} MiB`);
