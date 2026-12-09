#!/usr/bin/env node
// 真实 Chromium 效能审计：CDP 带宽/RTT 档位、真实网络加载记录、PerformanceObserver CLS、
// 真实输入交互响应、路由切换请求计数、三倍规模突发分块；并生成逐路由可回看账目与两档裁定。
// 用法：node scripts/audit.mjs            （完整矩阵）
//   ONLY=windows,targets VIEWPORTS=desktop PHASES=primary,sweep node scripts/audit.mjs
import { chromium } from "playwright";
import { spawn } from "node:child_process";
import { execSync } from "node:child_process";
import {
  mkdirSync, writeFileSync, readFileSync, existsSync, readdirSync, copyFileSync, statSync,
} from "node:fs";
import { resolve, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { homedir } from "node:os";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const ART = resolve(ROOT, "artifacts");
const ACCT_DIR = resolve(ART, "accounts");
const ROUTE_ACCT_DIR = resolve(ACCT_DIR, "routes");
const RUN_DIR = resolve(ART, "browser-runs");
const SHOT_DIR = resolve(ART, "screenshots");
for (const dir of [ART, ACCT_DIR, ROUTE_ACCT_DIR, RUN_DIR, SHOT_DIR]) mkdirSync(dir, { recursive: true });

const ONLY = (process.env.ONLY ?? "").split(",").map((s) => s.trim()).filter(Boolean);
const VIEWPORTS_FILTER = (process.env.VIEWPORTS ?? "").split(",").map((s) => s.trim()).filter(Boolean);
const PHASES = (process.env.PHASES ?? "primary,sweep,switch,warm,scale,reports")
  .split(",").map((s) => s.trim()).filter(Boolean);
const AUDIT_PORT = Number(process.env.AUDIT_PORT ?? 4321);

const manifest = JSON.parse(readFileSync(resolve(ROOT, "public/data/routes.json"), "utf8"));
const tiersDoc = JSON.parse(readFileSync(resolve(ROOT, "public/data/network-tiers.json"), "utf8"));
const TIERS = Object.fromEntries(tiersDoc.tiers.map((t) => [t.id, t]));
const VIEWPORTS = Object.fromEntries(tiersDoc.viewports.map((v) => [v.id, v]));
const GATES = manifest.gates;
const BATCH_ROWS = { windows: 8, targets: 8, charts: 6, controls: 6 };
const REP = Number(process.env.REP ?? 1);

const kb = (bytes) => (bytes / 1024);
const round1 = (n) => Math.round(n * 10) / 10;
const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, n));

// ---------- 运行环境：本地 Chromium +  vendored NSS 库 + 中文字体 ----------
function prepareBrowserEnv() {
  const libDir = resolve(ROOT, "runtime/chromium-libs/usr/lib/x86_64-linux-gnu");
  if (existsSync(libDir)) {
    process.env.LD_LIBRARY_PATH = [libDir, process.env.LD_LIBRARY_PATH].filter(Boolean).join(":");
  }
  const fontSrc = resolve(ROOT, "runtime/fonts/wqy-microhei.ttc");
  const fontHomes = [join(homedir(), ".local/share/fonts"), join(process.env.HOME ?? homedir(), ".local/share/fonts"), "/home/liang/.local/share/fonts"];
  for (const dir of new Set(fontHomes)) {
    try {
      mkdirSync(dir, { recursive: true });
      const target = join(dir, "wqy-microhei.ttc");
      if (existsSync(fontSrc) && !existsSync(target)) copyFileSync(fontSrc, target);
    } catch { /* 字体仅影响截图字形，不影响 DOM 文本测量 */ }
  }
  try { execSync("fc-cache -f >/dev/null 2>&1", { stdio: "ignore" }); } catch { /* ignore */ }
}

function findChromiumExecutable() {
  if (process.env.CHROME_PATH && existsSync(process.env.CHROME_PATH)) return process.env.CHROME_PATH;
  const roots = [
    process.env.PLAYWRIGHT_BROWSERS_PATH,
    join(homedir(), ".cache/ms-playwright"),
    "/home/liang/.cache/ms-playwright",
  ].filter(Boolean);
  for (const root of roots) {
    if (!existsSync(root)) continue;
    const dirs = readdirSync(root)
      .filter((name) => name.startsWith("chromium-") && !name.includes("headless"))
      .sort()
      .reverse();
    for (const dir of dirs) {
      const exe = resolve(root, dir, "chrome-linux64/chrome");
      if (existsSync(exe)) return exe;
    }
  }
  return undefined;
}

function startServer() {
  const child = spawn(process.execPath, [resolve(ROOT, "scripts/serve.mjs")], {
    cwd: ROOT,
    env: { ...process.env, PORT: String(AUDIT_PORT) },
    stdio: ["ignore", "pipe", "pipe"],
  });
  const events = [];
  child.stdout.on("data", (chunk) => {
    for (const line of chunk.toString().split("\n")) {
      const trimmed = line.trim();
      if (!trimmed.startsWith("{")) continue;
      try { events.push(JSON.parse(trimmed)); } catch { /* non-json */ }
    }
  });
  child.stderr.on("data", (chunk) => process.stderr.write(`[serve] ${chunk}`));
  return {
    child,
    events,
    baseUrl: `http://127.0.0.1:${AUDIT_PORT}`,
    async ready(timeoutMs = 12000) {
      const deadline = Date.now() + timeoutMs;
      while (Date.now() < deadline) {
        if (events.some((e) => e.ev === "listening")) return;
        await new Promise((r) => setTimeout(r, 100));
      }
      throw new Error("static server did not become ready");
    },
    stop() {
      try { child.kill("SIGTERM"); } catch { /* ignore */ }
    },
  };
}

// ---------- 注入页面的审计探针（真实浏览器内采集，非应用自报裁定） ----------
function auditorInit(cfg) {
  const A = (window.__SCHED_AUDIT__ = window.__SCHED_AUDIT__ || {});
  A.cls = { total: 0, totalExcludingInput: 0, entries: [] };
  A.interactions = [];
  A.feedback = [];
  A.readable = null;
  A.firstText = null;
  A.coverage = null;

  const describeNode = (node) => {
    if (!node || node.nodeType !== 1) return String(node || "");
    const el = node;
    let out = el.tagName ? el.tagName.toLowerCase() : "node";
    if (el.id) out += `#${el.id}`;
    if (typeof el.className === "string" && el.className.trim()) {
      out += "." + el.className.trim().split(/\s+/).slice(0, 3).join(".");
    }
    return out;
  };

  try {
    const observer = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (entry.entryType !== "layout-shift") continue;
        let inWindowTable = false;
        const descriptors = [];
        for (const source of entry.sources || []) {
          const node = source.node;
          if (node && node.nodeType === 1) {
            descriptors.push(describeNode(node));
            if (typeof node.closest === "function" && node.closest("#window-table")) inWindowTable = true;
          }
        }
        A.cls.total += entry.value;
        if (!entry.hadRecentInput) A.cls.totalExcludingInput += entry.value;
        if (A.cls.entries.length < 200) {
          A.cls.entries.push({
            value: Number(entry.value.toFixed(5)),
            startTime: Number(entry.startTime.toFixed(1)),
            hadRecentInput: !!entry.hadRecentInput,
            inWindowTable,
            descriptors,
          });
        }
      }
    });
    observer.observe({ type: "layout-shift", buffered: true });
  } catch (error) {
    A.clsError = String(error);
  }

  const clickSelector = [
    "[data-window-chip]", "#next-window-btn", "#prev-window-btn", "#window-select",
    "#controls-next-btn", "#controls-prev-btn", "#controls-locate-btn", "#controls-window-select",
    "a[data-route-link]", "#window-tbody tr[data-window-id]", "#control-window-body tr[data-window-id]",
  ].join(",");
  document.addEventListener("click", (event) => {
    const target = event.target;
    const hit = target && typeof target.closest === "function" ? target.closest(clickSelector) : null;
    if (!hit) return;
    A.interactions.push({
      kind: "click",
      at: Number(event.timeStamp.toFixed(1)),
      selector: describeNode(hit),
      id: hit.getAttribute("data-window-chip")
        || hit.getAttribute("data-window-id")
        || hit.getAttribute("data-route-link")
        || hit.id
        || null,
    });
  }, true);

  let lastFeedbackKey = "";
  const feedbackObserver = new MutationObserver(() => {
    const windowRow = document.querySelector("#window-tbody tr.is-selected");
    if (windowRow) {
      const id = windowRow.getAttribute("data-window-id") || "";
      const key = `window:${id}`;
      if (key !== lastFeedbackKey) {
        lastFeedbackKey = key;
        A.feedback.push({ kind: "window-highlight", at: Number(performance.now().toFixed(1)), id });
      }
    }
    const detail = document.querySelector("#controls-detail[data-selected-id]");
    if (detail && detail.getAttribute("data-selected-id")) {
      const id = detail.getAttribute("data-selected-id");
      const key = `controls:${id}`;
      if (key !== lastFeedbackKey) {
        lastFeedbackKey = key;
        A.feedback.push({ kind: "controls-detail", at: Number(performance.now().toFixed(1)), id });
      }
    }
  });
  feedbackObserver.observe(document, { subtree: true, attributes: true, attributeFilter: ["class", "data-selected-id"] });

  const fieldOk = (row, attrs) => attrs.every((attr) => {
    const cell = row.querySelector(`[data-field="${attr}"]`);
    return !!cell && cell.textContent.trim().length > 0;
  });

  const check = () => {
    const content = cfg.contentSelector ? document.querySelector(cfg.contentSelector) : document.body;
    const rows = Array.from(document.querySelectorAll(cfg.rowSelector));
    const complete = rows.filter((row) => fieldOk(row, cfg.fieldAttrs));
    const controlReady = !cfg.needsControl || !!document.querySelector(cfg.controlSelector);
    const now = Number(performance.now().toFixed(1));
    if (complete.length >= 1 && !A.firstText) A.firstText = { at: now, rows: complete.length };
    if (complete.length >= cfg.batchRows && controlReady && content && !A.readable) {
      A.readable = { at: now, rows: rows.length, complete: complete.length };
    }
    if (complete.length >= cfg.coverageRows && !A.coverage) {
      A.coverage = { at: now, rows: rows.length, complete: complete.length };
    }
    return { now, rows: rows.length, complete: complete.length, controlReady };
  };
  A.check = check;
  let queued = false;
  const mutationObserver = new MutationObserver(() => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; check(); });
  });
  mutationObserver.observe(document, { childList: true, subtree: true });
  const rafTick = () => { check(); requestAnimationFrame(rafTick); };
  requestAnimationFrame(rafTick);
}

// ---------- 网络采集 ----------
async function attachNetwork(context, page) {
  const cdp = await context.newCDPSession(page);
  const requests = new Map();
  cdp.on("Network.requestWillBeSent", (event) => {
    requests.set(event.requestId, {
      requestId: event.requestId,
      url: event.request.url,
      method: event.request.method,
      type: event.type,
      ts: event.timestamp,
      status: null,
      mimeType: null,
      encoded: null,
      finishedTs: null,
      failed: null,
      fromCache: false,
    });
  });
  cdp.on("Network.responseReceived", (event) => {
    const record = requests.get(event.requestId);
    if (!record) return;
    record.status = event.response.status;
    record.mimeType = event.response.mimeType;
    record.fromCache = !!(event.response.fromDiskCache || event.response.fromMemoryCache || event.response.fromPrefetchCache);
  });
  cdp.on("Network.loadingFinished", (event) => {
    const record = requests.get(event.requestId);
    if (record) { record.encoded = event.encodedDataLength; record.finishedTs = event.timestamp; }
  });
  cdp.on("Network.loadingFailed", (event) => {
    const record = requests.get(event.requestId);
    if (record) { record.failed = event.errorText; record.finishedTs = event.timestamp; }
  });
  await cdp.send("Network.enable");
  return {
    cdp,
    list: () => Array.from(requests.values()),
    ids: () => new Set(requests.keys()),
  };
}

async function applyThrottle(cdp, tier) {
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: tier.latencyMs,
    downloadThroughput: tier.downloadBytesPerSec,
    uploadThroughput: tier.uploadBytesPerSec,
  });
}

function routeConfigFor(route, dataset) {
  return {
    routeId: route.id,
    contentSelector: route.contentSelector,
    rowSelector: route.rowSelector,
    fieldAttrs: route.requiredFieldAttrs,
    batchRows: BATCH_ROWS[route.id] ?? 6,
    coverageRows: route.minReadableRows[dataset] ?? route.minReadableRows.baseline,
    needsControl: route.id === "windows",
    controlSelector: "[data-window-chip],#next-window-btn",
  };
}

async function waitForReadableMarker(page, timeoutMs = 12000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const marker = await page.evaluate(() => window.__SCHED_AUDIT__?.readable ?? null);
    if (marker) return marker;
    await new Promise((r) => setTimeout(r, 25));
  }
  return null;
}

async function waitForSettle(page, timeoutMs = 10000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const names = await page.evaluate(() => (window.__SCHED_AUDIT__?.marks ?? []).map((m) => m.name));
    if (names.includes("catalog:loaded") || names.includes("catalog:error")) {
      if (names.includes("late:chart-script-loaded") || names.some((n) => n.startsWith("late:chart-"))) {
        await page.waitForTimeout(450);
        return;
      }
    }
    await page.waitForTimeout(150);
  }
  await page.waitForTimeout(400);
}

async function collectPageEvidence(page, rowSelector = null) {
  return page.evaluate((selector) => {
    const A = window.__SCHED_AUDIT__ || {};
    const finalRowCount = selector ? document.querySelectorAll(selector).length : null;
    const resources = performance.getEntriesByType("resource").map((entry) => ({
      url: entry.name,
      initiatorType: entry.initiatorType,
      startTime: Number(entry.startTime.toFixed(1)),
      responseEnd: Number(entry.responseEnd.toFixed(1)),
      transferSize: entry.transferSize,
      encodedBodySize: entry.encodedBodySize,
      decodedBodySize: entry.decodedBodySize,
    }));
    return {
      marks: A.marks ?? [],
      feedChunks: A.feedChunks ?? [],
      selectionEvents: A.selectionEvents ?? [],
      errors: A.errors ?? [],
      cls: A.cls ?? null,
      interactions: A.interactions ?? [],
      feedback: A.feedback ?? [],
      readable: A.readable ?? null,
      firstText: A.firstText ?? null,
      coverage: A.coverage ?? null,
      resources,
      bodyTextLength: document.body.innerText.length,
      bootStillPresent: !!document.querySelector("#route-boot"),
      visibleSkeleton: Array.from(document.querySelectorAll(".skeleton")).some((el) => {
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
      }),
      finalRowCount,
    };
  }, rowSelector);
}

function classifyResource(record) {
  const url = record.url;
  if (record.type === "Document") return "document";
  if (record.type === "Stylesheet" || /\.css(\?|$)/.test(url)) return "style";
  if (url.includes("/assets/full-chart-")) return "chart-area-script";
  if (url.includes("/assets/") && /\.js(\?|$)/.test(url)) return "script";
  if (url.includes("targets-full")) return "catalog-full-data";
  if (url.includes("windows.")) return "window-feed-data";
  if (url.includes("routes.json") || url.includes("network-tiers.json")) return "manifest-data";
  if (record.type === "Fetch" || record.type === "XHR") return "data-other";
  return "other";
}

async function runInteraction(page, route) {
  const interaction = route.interaction;
  if (!interaction) return null;
  try {
    if (route.id === "windows") {
      const chips = page.locator("[data-window-chip]");
      const count = await chips.count();
      if (count === 0) return { attempted: true, ok: false, reason: "no chips" };
      const index = Math.min(interaction.clickIndex, count - 1);
      const target = chips.nth(index);
      const clickedId = await target.getAttribute("data-window-chip");
      await target.scrollIntoViewIfNeeded({ timeout: 2000 }).catch(() => {});
      await target.click({ timeout: 5000 });
      await page.waitForFunction((id) => {
        const row = document.querySelector("#window-tbody tr.is-selected");
        const marker = document.querySelector("#mini-marker[data-active='true']");
        return !!row && row.getAttribute("data-window-id") === id && !!marker;
      }, clickedId, { timeout: 2500, polling: 16 });
      const evidence = await page.evaluate(() => {
        const A = window.__SCHED_AUDIT__;
        return { clicks: A.interactions.slice(-3), feedback: A.feedback.slice(-4), readableAt: A.readable?.at ?? null };
      });
      const clickEvent = [...evidence.clicks].reverse().find((c) => c.kind === "click");
      const feedbackEvent = [...evidence.feedback].reverse().find((f) => f.kind === "window-highlight" && f.id === clickedId);
      return {
        attempted: true, ok: true, target: `[data-window-chip]:nth(${index})`, clickedId,
        clickEventAt: clickEvent?.at ?? null,
        feedbackAt: feedbackEvent?.at ?? null,
        clickToFeedbackMs: clickEvent && feedbackEvent ? round1(feedbackEvent.at - clickEvent.at) : null,
        readableToFeedbackMs: feedbackEvent && evidence.readableAt ? round1(feedbackEvent.at - evidence.readableAt) : null,
      };
    }
    if (route.id === "controls") {
      const beforeId = await page.getAttribute("#controls-detail", "data-selected-id");
      await page.click(interaction.clickSelector, { timeout: 5000 });
      await page.waitForFunction((before) => {
        const detail = document.querySelector("#controls-detail[data-selected-id]");
        const row = document.querySelector("#control-window-body tr.is-selected");
        const id = detail?.getAttribute("data-selected-id");
        return !!id && id !== before && !!row;
      }, beforeId ?? "", { timeout: 2500, polling: 16 });
      const evidence = await page.evaluate(() => {
        const A = window.__SCHED_AUDIT__;
        return { clicks: A.interactions.slice(-3), feedback: A.feedback.slice(-4), readableAt: A.readable?.at ?? null, now: performance.now() };
      });
      const clickEvent = [...evidence.clicks].reverse().find((c) => c.selector?.includes("controls-next-btn") || c.kind === "click");
      const feedbackEvent = [...evidence.feedback].reverse().find((f) => f.kind === "controls-detail");
      return {
        attempted: true, ok: true, target: interaction.clickSelector,
        beforeId: beforeId ?? null, clickedId: feedbackEvent?.id ?? null,
        clickEventAt: clickEvent?.at ?? null,
        feedbackAt: feedbackEvent?.at ?? null,
        clickToFeedbackMs: clickEvent && feedbackEvent ? round1(feedbackEvent.at - clickEvent.at) : null,
        readableToFeedbackMs: feedbackEvent && evidence.readableAt ? round1(feedbackEvent.at - evidence.readableAt) : null,
      };
    }
  } catch (error) {
    return { attempted: true, ok: false, reason: String(error) };
  }
  return null;
}

let runSeq = 0;
async function runRouteLoad(browser, options) {
  const {
    label, route, tierId, viewportId, dataset = "baseline", runtime = {},
    doInteraction = true, screenshot = true,
  } = options;
  runSeq += 1;
  const runId = `${String(runSeq).padStart(2, "0")}-${label}`;
  const tier = TIERS[tierId];
  const viewport = VIEWPORTS[viewportId];
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    colorScheme: "light",
  });
  const runtimeConfig = { dataset, ...runtime };
  await context.addInitScript(auditorInit, routeConfigFor(route, dataset));
  await context.addInitScript((cfg) => { window.__SCHED_RUNTIME__ = cfg; }, runtimeConfig);
  const page = await context.newPage();
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(String(error)));
  const network = await attachNetwork(context, page);
  await applyThrottle(network.cdp, tier);

  const startedAt = new Date().toISOString();
  const navWallStart = Date.now();
  let navigationError = null;
  try {
    await page.goto(`${options.baseUrl}${route.path}`, { waitUntil: "commit", timeout: 30000 });
  } catch (error) {
    navigationError = String(error);
  }
  const readableMarker = await waitForReadableMarker(page, 12000);
  let interaction = null;
  if (doInteraction && route.interaction && readableMarker) {
    interaction = await runInteraction(page, route);
  }
  await waitForSettle(page);
  const evidence = await collectPageEvidence(page, route.rowSelector);
  const wallMs = Date.now() - navWallStart;

  const cdpRecords = network.list();
  const documentRecord = cdpRecords.find((r) => r.type === "Document");
  const docTs = documentRecord?.ts ?? cdpRecords[0]?.ts ?? 0;
  const rtByUrl = new Map(evidence.resources.map((r) => [r.url, r]));
  const resources = cdpRecords.map((record) => {
    const rt = rtByUrl.get(record.url);
    return {
      url: record.url,
      path: record.url.replace(options.baseUrl, ""),
      role: classifyResource(record),
      type: record.type,
      method: record.method,
      status: record.status,
      mimeType: record.mimeType,
      wireBytes: record.encoded ?? null,
      rawBytes: rt?.decodedBodySize ?? rt?.encodedBodySize ?? null,
      transferSize: rt?.transferSize ?? null,
      startMsRelDoc: record.ts ? round1((record.ts - docTs) * 1000) : null,
      endMsRelDoc: record.finishedTs ? round1((record.finishedTs - docTs) * 1000) : null,
      rtStartMs: rt?.startTime ?? null,
      rtEndMs: rt?.responseEnd ?? null,
      fromCache: record.fromCache,
      failed: record.failed,
    };
  });

  const readableAt = evidence.readable?.at ?? readableMarker?.at ?? null;
  for (const resource of resources) {
    resource.relativeToReadableMs = resource.rtEndMs != null && readableAt != null
      ? round1(resource.rtEndMs - readableAt)
      : null;
  }

  const scriptStyleWire = resources
    .filter((r) => r.type === "Script" || r.type === "Stylesheet")
    .reduce((sum, r) => sum + (r.wireBytes ?? 0), 0);
  const scriptStyleRaw = resources
    .filter((r) => r.type === "Script" || r.type === "Stylesheet")
    .reduce((sum, r) => sum + (r.rawBytes ?? 0), 0);
  const documentWire = resources.filter((r) => r.role === "document").reduce((s, r) => s + (r.wireBytes ?? 0), 0);
  const dataWire = resources.filter((r) => r.role.startsWith("catalog") || r.role.startsWith("window") || r.role === "data-other").reduce((s, r) => s + (r.wireBytes ?? 0), 0);

  let screenshotPath = null;
  if (screenshot) {
    screenshotPath = resolve(SHOT_DIR, `${runId}.png`);
    await page.screenshot({ path: screenshotPath, fullPage: false }).catch(() => {});
  }

  const cls = evidence.cls ?? { total: 0, totalExcludingInput: 0, entries: [] };
  const tableShiftEntries = cls.entries.filter((e) => e.inWindowTable);
  const result = {
    runId, label, scenario: options.scenario ?? "route-load",
    routeId: route.id, routePath: route.path, routeTitle: route.title,
    tierId, tierLabel: tier.label, viewportId, viewportLabel: viewport.label ? `${viewport.width}×${viewport.height}` : `${viewport.width}×${viewport.height}`,
    dataset, runtime, startedAt, wallMs, navigationError,
    browserVersion: options.browserVersion,
    timing: {
      firstTextAt: evidence.firstText?.at ?? null,
      readableAt,
      coverageAt: evidence.coverage?.at ?? null,
      batchRows: routeConfigFor(route, dataset).batchRows,
      coverageRows: route.minReadableRows[dataset] ?? route.minReadableRows.baseline,
      finalRows: evidence.finalRowCount ?? evidence.coverage?.rows ?? evidence.readable?.rows ?? null,
      milestoneRows: evidence.readable?.rows ?? null,
      coverageMilestoneRows: evidence.coverage?.rows ?? null,
      finalComplete: evidence.coverage?.complete ?? null,
    },
    bytes: {
      scriptStyleWire, scriptStyleRaw, documentWire, dataWire,
      scriptStyleWireKiB: round1(kb(scriptStyleWire)),
      scriptStyleRawKiB: round1(kb(scriptStyleRaw)),
      documentWireKiB: round1(kb(documentWire)),
    },
    cls: {
      total: round1(cls.total * 1000) / 1000,
      totalExcludingInput: round1(cls.totalExcludingInput * 1000) / 1000,
      entryCount: cls.entries.length,
      tableShiftCount: tableShiftEntries.length,
      tableShiftValues: tableShiftEntries.map((e) => e.value),
      entries: cls.entries.slice(0, 50),
      clsError: cls.clsError ?? null,
    },
    interaction,
    resources,
    marks: evidence.marks,
    feedChunks: evidence.feedChunks,
    appErrors: evidence.errors,
    pageErrors,
    bootStillPresent: evidence.bootStillPresent,
    visibleSkeleton: evidence.visibleSkeleton,
    bodyTextLength: evidence.bodyTextLength,
    screenshot: screenshotPath ? `artifacts/screenshots/${runId}.png` : null,
  };
  writeFileSync(resolve(RUN_DIR, `${runId}.json`), JSON.stringify(result, null, 2));
  await context.close().catch(() => {});
  return result;
}

// ---------- 路由切换矩阵（从 /windows 出发，逐次级路由） ----------
async function runSwitchMatrix(browser, baseUrl, browserVersion) {
  const cases = [];
  const switchRoutes = manifest.routes.filter((r) => r.id !== "windows");
  const matrix = [];
  for (const tierId of ["station-low", "station-mid", "campus-high"]) {
    const viewports = tierId === "station-low" ? ["desktop", "tablet"] : ["desktop"];
    for (const viewportId of viewports) matrix.push({ tierId, viewportId });
  }

  for (const cell of matrix) {
    const tier = TIERS[cell.tierId];
    const viewport = VIEWPORTS[cell.viewportId];
    const context = await browser.newContext({
      viewport: { width: viewport.width, height: viewport.height },
      locale: "zh-CN", timezoneId: "Asia/Shanghai", colorScheme: "light",
    });
    await context.addInitScript(auditorInit, routeConfigFor(manifest.routes.find((r) => r.id === "windows"), "baseline"));
    await context.addInitScript((cfg) => { window.__SCHED_RUNTIME__ = cfg; }, { dataset: "baseline" });
    const page = await context.newPage();
    const pageErrors = [];
    page.on("pageerror", (e) => pageErrors.push(String(e)));
    const network = await attachNetwork(context, page);
    await applyThrottle(network.cdp, tier);
    await page.goto(baseUrl + "/windows", { waitUntil: "commit", timeout: 30000 });
    await waitForReadableMarker(page, 12000);
    await page.waitForTimeout(350);

    for (const targetRoute of switchRoutes) {
      // 确保从首个路由 /windows 发起切换
      const onWindows = await page.evaluate(() => !!document.querySelector("#window-view"));
      if (!onWindows) {
        await page.click('a[data-route-link="/windows"]', { timeout: 5000 }).catch(() => {});
        await page.waitForFunction(() => !!document.querySelector("#window-view") && document.querySelectorAll("#window-tbody tr[data-window-id]").length >= 23, null, { timeout: 6000, polling: 16 });
        await page.waitForTimeout(150);
      }
      const beforeIds = network.ids();
      const clickStart = await page.evaluate(() => performance.now());
      const navClick = page.locator(`a[data-route-link="${targetRoute.path}"]`);
      await navClick.click({ timeout: 5000 });
      const switchWallStart = Date.now();
      const probe = await waitForRouteReadable(page, targetRoute, "baseline", 1200);
      await page.waitForTimeout(450); // 等待懒加载块完成与网络记录收口
      const afterIds = network.ids();
      const newRequests = network.list().filter((r) => !beforeIds.has(r.requestId));
      const clickEvent = await page.evaluate((start) => {
        const A = window.__SCHED_AUDIT__;
        const navClicks = (A?.interactions ?? []).filter((i) => i.kind === "click" && i.id && i.id.includes("/"));
        const last = navClicks[navClicks.length - 1];
        return { clickAt: last?.at ?? start, now: performance.now() };
      }, clickStart);
      const readableAt = probe?.now ?? null;
      const switchReadableMs = readableAt != null ? round1(readableAt - clickEvent.clickAt) : null;
      const evidence = await collectPageEvidence(page);
      const runId = `switch-${cell.tierId}-${cell.viewportId}-${targetRoute.id}`;
      const record = {
        runId, scenario: "route-switch",
        tierId: cell.tierId, tierLabel: tier.label,
        viewportId: cell.viewportId, viewportLabel: `${viewport.width}×${viewport.height}`,
        fromRoute: "/windows", toRouteId: targetRoute.id, toRoutePath: targetRoute.path,
        newRequestCount: newRequests.length,
        newRequests: newRequests.map((r) => ({
          path: r.url.replace(baseUrl, ""), role: classifyResource(r), type: r.type,
          wireBytes: r.encoded, status: r.status, failed: r.failed,
        })),
        switchReadableMs,
        wallMs: Date.now() - switchWallStart,
        probe,
        blankOrSkeleton: evidence.bootStillPresent || evidence.visibleSkeleton || evidence.bodyTextLength < 200,
        bodyTextLength: evidence.bodyTextLength,
        pageErrors,
        passedRequestLimit: newRequests.length <= GATES.switchMaxNewRequests,
        passedTiming: switchReadableMs != null && switchReadableMs <= GATES.switchReadableMaxMs,
      };
      cases.push(record);
      writeFileSync(resolve(RUN_DIR, `${runId}.json`), JSON.stringify(record, null, 2));
    }
    await context.close().catch(() => {});
  }
  return cases;
}

async function waitForRouteReadable(page, route, dataset, timeoutMs) {
  const cfg = routeConfigFor(route, dataset);
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    last = await page.evaluate((config) => {
      const rows = Array.from(document.querySelectorAll(config.rowSelector));
      const complete = rows.filter((row) => config.fieldAttrs.every((attr) => {
        const cell = row.querySelector(`[data-field="${attr}"]`);
        return !!cell && cell.textContent.trim().length > 0;
      }));
      const content = config.contentSelector ? document.querySelector(config.contentSelector) : document.body;
      return { now: Number(performance.now().toFixed(1)), rows: rows.length, complete: complete.length, hasContent: !!content };
    }, cfg);
    if (last.hasContent && last.complete >= cfg.coverageRows) return last;
    await new Promise((r) => setTimeout(r, 20));
  }
  return last;
}

// ---------- 冷/温 CLS 对照 ----------
async function runWarmCls(browser, baseUrl, browserVersion) {
  const results = [];
  for (const viewportId of ["desktop", "tablet"]) {
    const tier = TIERS["station-low"];
    const viewport = VIEWPORTS[viewportId];
    const context = await browser.newContext({
      viewport: { width: viewport.width, height: viewport.height },
      locale: "zh-CN", timezoneId: "Asia/Shanghai", colorScheme: "light",
    });
    await context.addInitScript(auditorInit, routeConfigFor(manifest.routes.find((r) => r.id === "windows"), "baseline"));
    await context.addInitScript((cfg) => { window.__SCHED_RUNTIME__ = cfg; }, { dataset: "baseline" });
    const page = await context.newPage();
    const network = await attachNetwork(context, page);
    await applyThrottle(network.cdp, tier);
    const collectCls = async (label) => {
      await page.goto(baseUrl + "/windows", { waitUntil: "commit", timeout: 30000 });
      await waitForReadableMarker(page, 12000);
      await waitForSettle(page);
      const evidence = await collectPageEvidence(page);
      const cls = evidence.cls ?? { total: 0, totalExcludingInput: 0, entries: [] };
      const record = {
        runId: `warm-cls-${viewportId}-${label}`, scenario: "cls-" + label,
        tierId: "station-low", viewportId, viewportLabel: `${viewport.width}×${viewport.height}`,
        condition: label, clsTotal: round1(cls.total * 1000) / 1000,
        clsExcludingInput: round1(cls.totalExcludingInput * 1000) / 1000,
        tableShiftCount: cls.entries.filter((e) => e.inWindowTable).length,
        entries: cls.entries.slice(0, 50),
        browserVersion,
      };
      writeFileSync(resolve(RUN_DIR, `${record.runId}.json`), JSON.stringify(record, null, 2));
      results.push(record);
    };
    await collectCls("cold");
    await collectCls("warm");
    await context.close().catch(() => {});
  }
  return results;
}

// ---------- 三倍规模 + 突发分块 ----------
async function runScaleScenario(browser, baseUrl, browserVersion) {
  const scaleRuns = [];
  const streamControlRuns = [];
  const windowsRoute = manifest.routes.find((r) => r.id === "windows");

  for (let rep = 1; rep <= 3; rep += 1) {
    const run = await runRouteLoad(browser, {
      baseUrl, browserVersion,
      label: `scale3-burst-${rep}`, scenario: "scale3-burst",
      route: windowsRoute, tierId: "station-low", viewportId: "desktop",
      dataset: "scale3", runtime: { burst: "large" }, doInteraction: true,
    });
    scaleRuns.push(run);
  }
  for (let rep = 1; rep <= 2; rep += 1) {
    const run = await runRouteLoad(browser, {
      baseUrl, browserVersion,
      label: `baseline-stream-control-${rep}`, scenario: "baseline-stream-control",
      route: windowsRoute, tierId: "station-low", viewportId: "desktop",
      dataset: "baseline", runtime: { feed: "stream" }, doInteraction: false,
    });
    streamControlRuns.push(run);
  }

  // 规模下的次级路由切换请求界限（不放宽）
  const switchCases = [];
  const tier = TIERS["station-low"];
  const viewport = VIEWPORTS.desktop;
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    locale: "zh-CN", timezoneId: "Asia/Shanghai", colorScheme: "light",
  });
  await context.addInitScript(auditorInit, routeConfigFor(windowsRoute, "scale3"));
  await context.addInitScript((cfg) => { window.__SCHED_RUNTIME__ = cfg; }, { dataset: "scale3", burst: "large" });
  const page = await context.newPage();
  const network = await attachNetwork(context, page);
  await applyThrottle(network.cdp, tier);
  await page.goto(baseUrl + "/windows", { waitUntil: "commit", timeout: 30000 });
  await waitForReadableMarker(page, 15000);
  await waitForSettle(page, 12000);
  for (const targetRoute of manifest.routes.filter((r) => r.id !== "windows")) {
    const beforeIds = network.ids();
    await page.locator(`a[data-route-link="${targetRoute.path}"]`).click({ timeout: 5000 });
    const probe = await waitForRouteReadable(page, targetRoute, "scale3", 1500);
    await page.waitForTimeout(450);
    const newRequests = network.list().filter((r) => !beforeIds.has(r.requestId));
    const record = {
      runId: `scale-switch-${targetRoute.id}`, scenario: "scale-route-switch",
      tierId: "station-low", viewportId: "desktop", dataset: "scale3",
      toRouteId: targetRoute.id, newRequestCount: newRequests.length,
      newRequests: newRequests.map((r) => ({ path: r.url.replace(baseUrl, ""), role: classifyResource(r), wireBytes: r.encoded })),
      probe,
      passedRequestLimit: newRequests.length <= GATES.switchMaxNewRequests,
    };
    switchCases.push(record);
    writeFileSync(resolve(RUN_DIR, `${record.runId}.json`), JSON.stringify(record, null, 2));
  }
  await context.close().catch(() => {});
  return { scaleRuns, streamControlRuns, switchCases };
}

// ---------- 判定与账目生成 ----------
function median(values) {
  const sorted = [...values].filter((v) => v != null).sort((a, b) => a - b);
  if (sorted.length === 0) return null;
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function evaluateGates(state) {
  const checks = [];
  const add = (id, title, passed, detail) => checks.push({ id, title, passed: !!passed, detail });
  const primaryLowDesktop = state.primaryRuns.filter((r) => r.tierId === "station-low" && r.viewportId === "desktop");
  const primaryLowTablet = state.primaryRuns.filter((r) => r.tierId === "station-low" && r.viewportId === "tablet");

  // R1 时序 + 晚资源顺序（每条路由，最低档，两视口）
  for (const run of [...primaryLowDesktop, ...primaryLowTablet]) {
    const readable = run.timing.readableAt;
    const lateChart = run.resources.find((r) => r.role === "chart-area-script");
    const lateCatalog = run.resources.find((r) => r.role === "catalog-full-data");
    const timingOk = readable != null && readable <= GATES.readableMaxMs;
    const chartOrder = lateChart?.rtEndMs != null && readable != null && readable < lateChart.rtEndMs;
    const catalogOrder = lateCatalog?.rtEndMs != null && readable != null && readable < lateCatalog.rtEndMs;
    add(`R1-${run.routeId}-${run.viewportId}`, `R1 可读正文≤1.8s 且早于图表脚本/全量目录（${run.routeTitle}·${run.viewportLabel}）`,
      timingOk && chartOrder && catalogOrder,
      { readableAtMs: readable, limitMs: GATES.readableMaxMs, chartEndMs: lateChart?.rtEndMs ?? null, catalogEndMs: lateCatalog?.rtEndMs ?? null, chartOrder, catalogOrder });
  }

  // R1 扩展到中/高档位扫描：同一构建产物在各带宽档均须满足时序与顺序
  for (const run of state.sweepRuns ?? []) {
    const readable = run.timing.readableAt;
    const lateChart = run.resources.find((r) => r.role === "chart-area-script");
    const lateCatalog = run.resources.find((r) => r.role === "catalog-full-data");
    const timingOk = readable != null && readable <= GATES.readableMaxMs;
    const chartOrder = lateChart?.rtEndMs != null && readable != null && readable < lateChart.rtEndMs;
    const catalogOrder = lateCatalog?.rtEndMs != null && readable != null && readable < lateCatalog.rtEndMs;
    add(`R1-sweep-${run.routeId}-${run.tierId}`, `R1 各带宽档时序（${run.routeTitle}·${run.tierLabel}）`,
      timingOk && chartOrder && catalogOrder,
      { tier: run.tierId, readableAtMs: readable, chartEndMs: lateChart?.rtEndMs ?? null, catalogEndMs: lateCatalog?.rtEndMs ?? null });
  }

  // R2 字节 + 行覆盖（首路由 windows 最低档桌面为主，其余路由字节同样核对）
  const windowsDesktop = primaryLowDesktop.find((r) => r.routeId === "windows");
  const byteLimit = GATES.criticalScriptStyleBytes;
  add("R2-bytes-windows", "R2 首屏脚本+样式传输≤260KB（windows 最低档桌面，CDP 实际下载）",
    windowsDesktop?.bytes.scriptStyleWire <= byteLimit,
    { scriptStyleWireBytes: windowsDesktop?.bytes.scriptStyleWire, limitBytes: byteLimit, kiB: windowsDesktop?.bytes.scriptStyleWireKiB, rawKiB: windowsDesktop?.bytes.scriptStyleRawKiB });
  for (const run of primaryLowDesktop) {
    add(`R2-bytes-${run.routeId}`, `R2 脚本+样式传输≤260KB（${run.routeTitle}）`,
      run.bytes.scriptStyleWire <= byteLimit,
      { scriptStyleWireBytes: run.bytes.scriptStyleWire, kiB: run.bytes.scriptStyleWireKiB });
  }
  const expectedRows = manifest.routes.find((r) => r.id === "windows").firstScreenWindowRows.baseline;
  const coverageRequired = Math.ceil(expectedRows * GATES.rowCoverageRatio);
  add("R2-rows", "R2 首屏可见目标行≥样例首屏窗口行 95%（24 行）",
    (windowsDesktop?.timing.finalRows ?? 0) >= coverageRequired,
    { renderedRows: windowsDesktop?.timing.finalRows, expectedRows, requiredRows: coverageRequired });

  // R3 切换
  for (const c of state.switchCases) {
    add(`R3-${c.tierId}-${c.viewportId}-${c.toRouteId}`,
      `R3 切换→${c.toRouteId}：新增请求≤2 且 ${GATES.switchReadableMaxMs}ms 内正文完整（${c.tierLabel}·${c.viewportLabel}）`,
      c.passedRequestLimit && c.passedTiming && !c.blankOrSkeleton,
      { newRequests: c.newRequestCount, limit: GATES.switchMaxNewRequests, switchReadableMs: c.switchReadableMs, limitMs: GATES.switchReadableMaxMs, blankOrSkeleton: c.blankOrSkeleton });
  }

  // R4 控件响应
  for (const run of state.primaryRuns.filter((r) => r.interaction)) {
    const ia = run.interaction;
    const ok = ia.ok && ia.clickToFeedbackMs != null && ia.clickToFeedbackMs <= GATES.controlResponseMaxMs
      && (ia.readableToFeedbackMs == null || ia.readableToFeedbackMs <= GATES.controlResponseMaxMs);
    add(`R4-${run.routeId}-${run.tierId}-${run.viewportId}`,
      `R4 控件在正文后≤400ms 产生高亮反馈（${run.routeTitle}·${run.tierLabel}·${run.viewportLabel}）`,
      ok,
      { target: ia.target, clickedId: ia.clickedId, clickToFeedbackMs: ia.clickToFeedbackMs, readableToFeedbackMs: ia.readableToFeedbackMs, limitMs: GATES.controlResponseMaxMs });
  }

  // R5 CLS 冷/温 + 表行位置
  for (const run of state.primaryRuns) {
    add(`R5-cls-${run.routeId}-${run.viewportId}`,
      `R5 冷启动 CLS≤0.05 且无窗口表行位移（${run.routeTitle}·${run.viewportLabel}）`,
      run.cls.totalExcludingInput <= GATES.clsMaxColdWarm && run.cls.tableShiftCount === 0,
      { cls: run.cls.totalExcludingInput, limit: GATES.clsMaxColdWarm, tableShiftCount: run.cls.tableShiftCount });
  }
  for (const run of state.sweepRuns ?? []) {
    add(`R5-sweep-cls-${run.routeId}-${run.tierId}`,
      `R5 各带宽档 CLS≤0.05 且无表行位移（${run.routeTitle}·${run.tierLabel}）`,
      run.cls.totalExcludingInput <= GATES.clsMaxColdWarm && run.cls.tableShiftCount === 0,
      { tier: run.tierId, cls: run.cls.totalExcludingInput, tableShiftCount: run.cls.tableShiftCount });
  }
  for (const rec of state.warmCls) {
    add(`R5-warm-${rec.viewportId}-${rec.condition}`, `R5 ${rec.condition === "warm" ? "二次访问（缓存）" : "同上下文冷启动对照"} CLS≤0.05 且无表行位移（${rec.viewportLabel}）`,
      rec.clsExcludingInput <= GATES.clsMaxColdWarm && rec.tableShiftCount === 0,
      { cls: rec.clsExcludingInput, limit: GATES.clsMaxColdWarm, tableShiftCount: rec.tableShiftCount, condition: rec.condition });
  }

  // R6 互换条款（本构建位于严格区，公式仍显式核算）
  const t = windowsDesktop?.timing.readableAt ?? null;
  const bytes = windowsDesktop?.bytes.scriptStyleWire ?? 0;
  let allowedBytes = GATES.criticalScriptStyleBytes;
  if (t != null && t > GATES.readableMaxMs) {
    const relaxSteps = Math.ceil((t - GATES.readableMaxMs) / 100);
    allowedBytes = GATES.criticalScriptStyleBytes - relaxSteps * 15 * 1024;
  }
  const r6Ok = t != null && t <= GATES.readableHardMaxMs && bytes <= GATES.hardScriptStyleBytes && bytes <= allowedBytes
    && (windowsDesktop?.interaction?.clickToFeedbackMs ?? 0) <= GATES.controlResponseMaxMs
    && (windowsDesktop?.cls.totalExcludingInput ?? 1) <= GATES.clsMaxColdWarm;
  add("R6-exchange", "R6 时序/字节互换核算（时刻≤2.2s、字节≤300KB，控件与位移界限不放宽）",
    r6Ok, { readableAtMs: t, hardMaxMs: GATES.readableHardMaxMs, wireBytes: bytes, hardBytes: GATES.hardScriptStyleBytes, allowedBytesAtTiming: allowedBytes });

  // R7 规模扩展
  const scaleTimes = state.scale.scaleRuns.map((r) => r.timing.readableAt);
  const controlTimes = state.scale.streamControlRuns.map((r) => r.timing.readableAt);
  const scaleMedian = median(scaleTimes);
  const controlMedian = median(controlTimes);
  const ratio = scaleMedian != null && controlMedian ? scaleMedian / controlMedian : null;
  const scaleClsMax = Math.max(...state.scale.scaleRuns.map((r) => r.cls.totalExcludingInput));
  const scaleTableShift = state.scale.scaleRuns.reduce((s, r) => s + r.cls.tableShiftCount, 0);
  add("R7-timing-ratio", "R7 三倍规模+大突发块：可读时刻≤基线流对照 1.4 倍",
    ratio != null && ratio <= GATES.scaleReadableRatio,
    { scaleMedianMs: round1(scaleMedian), baselineStreamMedianMs: round1(controlMedian), ratio: ratio ? round1(ratio * 100) / 100 : null, limitRatio: GATES.scaleReadableRatio, scaleTimes, controlTimes });
  add("R7-cls", "R7 规模下 CLS≤0.07 且无窗口表行位移",
    scaleClsMax <= GATES.clsMaxScale && scaleTableShift === 0,
    { scaleClsMax, limit: GATES.clsMaxScale, tableShiftCount: scaleTableShift });
  for (const c of state.scale.switchCases) {
    add(`R7-switch-${c.toRouteId}`, `R7 规模下切换→${c.toRouteId} 请求界限≤2 不放宽`,
      c.passedRequestLimit, { newRequests: c.newRequestCount, limit: GATES.switchMaxNewRequests });
  }

  const failed = checks.filter((c) => !c.passed);
  return { checks, failedCount: failed.length, passed: failed.length === 0 };
}

function roleLabel(role) {
  return ({
    document: "文档 HTML", style: "样式 CSS", script: "首屏脚本 JS",
    "chart-area-script": "图表区脚本（延迟）", "catalog-full-data": "目标目录全量资源（延迟）",
    "window-feed-data": "窗口馈源数据", "manifest-data": "路由/档位清单", "data-other": "其他数据", other: "其他",
  })[role] ?? role;
}

function buildRouteAccount(route, state, gates) {
  const desktop = state.primaryRuns.find((r) => r.routeId === route.id && r.tierId === "station-low" && r.viewportId === "desktop");
  const tablet = state.primaryRuns.find((r) => r.routeId === route.id && r.tierId === "station-low" && r.viewportId === "tablet");
  const switches = state.switchCases.filter((c) => c.toRouteId === route.id);
  const routeChecks = gates.checks.filter((c) => c.id.startsWith(`R1-${route.id}-`) || c.id.startsWith(`R2-bytes-${route.id}`)
    || c.id.startsWith(`R3-station-low-`) && c.id.endsWith(`-${route.id}`)
    || c.id.startsWith(`R4-${route.id}-`) || c.id.startsWith(`R5-cls-${route.id}-`)
    || c.id.startsWith(`R1-sweep-${route.id}-`) || c.id.startsWith(`R5-sweep-cls-${route.id}-`));
  const verdict = routeChecks.every((c) => c.passed) && switches.every((c) => c.passedRequestLimit && c.passedTiming && !c.blankOrSkeleton);

  const lines = [];
  lines.push(`# 路由账目 · ${route.title}（${route.path}）`);
  lines.push("");
  lines.push(`- 路由 ID：\`${route.id}\` · 入口形态：${route.entry === "eager" ? "首路由内联关键渲染（eager）" : "懒加载路由块（lazy chunk）"}`);
  lines.push(`- 裁定条件：真实 Chromium ${state.browserVersion} · 最低带宽档 \`station-low\`（512 kbps / RTT 300 ms）· 视口桌面 1440×900（另测台站平板 768×1024）`);
  lines.push(`- 构建产物：\`dist/\`（Vite 构建，零运行时第三方依赖）· 审计运行 ${state.runStartedAt}`);
  lines.push(`- **逐路由裁定：${verdict ? "✅ 放行（PASS）" : "⛔ 退回（RETURN）"}**`);
  lines.push("");
  if (desktop) {
    lines.push("## 首屏资源归属与字节分解（该次真实浏览器加载记录）");
    lines.push("");
    lines.push(`运行记录：\`artifacts/browser-runs/${desktop.runId}.json\` · 截图：\`${desktop.screenshot ?? "—"}\``);
    lines.push("");
    lines.push("| 归属 | 资源 | 类型 | 状态 | 传输字节(CDP) | 原始字节 | 完成相对正文 (ms) | 相对文档起点完成 (ms) | 退回/失败 |");
    lines.push("| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |");
    for (const r of desktop.resources) {
      const name = r.path.split("/").pop() || r.path;
      const rel = r.relativeToReadableMs == null ? "—" : (r.relativeToReadableMs >= 0 ? `+${r.relativeToReadableMs}` : `${r.relativeToReadableMs}`);
      lines.push(`| ${roleLabel(r.role)} | \`${name.slice(0, 46)}\` | ${r.type} | ${r.status ?? "—"} | ${r.wireBytes ?? "—"} | ${r.rawBytes ?? "—"} | ${rel} | ${r.endMsRelDoc ?? "—"} | ${r.failed ? `⚠️ ${r.failed}` : "无"} |`);
    }
    lines.push("");
    lines.push("**字节分解（浏览器实际下载，gzip 后 wire bytes）**");
    lines.push("");
    lines.push(`- 文档 HTML：${desktop.bytes.documentWire} B（${desktop.bytes.documentWireKiB} KiB）`);
    lines.push(`- 首屏脚本 + 样式合计：**${desktop.bytes.scriptStyleWire} B（${desktop.bytes.scriptStyleWireKiB} KiB）**；未压缩原始合计 ${desktop.bytes.scriptStyleRaw} B（${desktop.bytes.scriptStyleRawKiB} KiB）；上限 ${GATES.criticalScriptStyleBytes} B（260 KiB）`);
    lines.push(`- 数据资源（目录/馈源）：${desktop.bytes.dataWire} B（不计入脚本样式上限）`);
    lines.push("");
    lines.push("## 呈现时序（页面 performance 时钟，ms 自导航起点）");
    lines.push("");
    lines.push(`- 首条可读文本 \`firstTextAt\`：${desktop.timing.firstTextAt ?? "—"} ms`);
    lines.push(`- 首屏可读正文里程碑 \`readableAt\`（≥${desktop.timing.batchRows} 行且字段完整）：**${desktop.timing.readableAt ?? "—"} ms**（界限 ${GATES.readableMaxMs} ms）`);
    lines.push(`- 95% 行覆盖里程碑 \`coverageAt\`（≥${desktop.timing.coverageRows} 行）：${desktop.timing.coverageAt ?? "—"} ms；最终渲染行 ${desktop.timing.finalRows}`);
    const chart = desktop.resources.find((r) => r.role === "chart-area-script");
    const catalog = desktop.resources.find((r) => r.role === "catalog-full-data");
    lines.push(`- 图表区脚本完成：${chart?.rtEndMs ?? "未加载"} ms（须晚于 readable：${chart?.rtEndMs != null && desktop.timing.readableAt != null && desktop.timing.readableAt < chart.rtEndMs ? "满足 ✅" : "不满足 ⛔"}）`);
    lines.push(`- 目标目录全量资源完成：${catalog?.rtEndMs ?? "未加载"} ms（须晚于 readable：${catalog?.rtEndMs != null && desktop.timing.readableAt != null && desktop.timing.readableAt < catalog.rtEndMs ? "满足 ✅" : "不满足 ⛔"}）`);
    lines.push(`- 应用侧标记：${desktop.marks.map((m) => `${m.name}@${Math.round(m.at)}`).slice(0, 18).join("；")}`);
    lines.push("");
    lines.push("## 交互与位移");
    lines.push("");
    if (desktop.interaction) {
      const ia = desktop.interaction;
      lines.push(`- 控件交互（真实 Chromium 输入）：目标 \`${ia.target}\` → 选中 \`${ia.clickedId ?? "—"}\`；点击→高亮反馈 ${ia.clickToFeedbackMs ?? "—"} ms；正文里程碑→反馈 ${ia.readableToFeedbackMs ?? "—"} ms（界限 ${GATES.controlResponseMaxMs} ms）；结果 ${ia.ok ? "✅ 高亮反馈已观测" : "⛔ " + ia.reason}`);
    } else {
      lines.push("- 本路由无首屏图表控件交互项（控件响应在 `/windows` 与 `/controls` 账目核验）。");
    }
    lines.push(`- CLS（剔除近期输入）：${desktop.cls.totalExcludingInput}（界限 ${GATES.clsMaxColdWarm}）；位移事件 ${desktop.cls.entryCount} 条；发生在 \`#window-table\` 行位置的位移：**${desktop.cls.tableShiftCount}** 条`);
    if (desktop.cls.entries.length) {
      lines.push("- 位移明细（前 10 条）：");
      for (const entry of desktop.cls.entries.slice(0, 10)) {
        lines.push(`  - value=${entry.value} at=${entry.startTime}ms tableRow=${entry.inWindowTable} sources=[${entry.descriptors.join(", ")}]${entry.hadRecentInput ? " (hadRecentInput)" : ""}`);
      }
    } else {
      lines.push("- 未采集到任何 layout-shift 事件（保留尺寸/固定滚动区/系统字体栈生效）。");
    }
    lines.push(`- 退回触发：网络失败 ${desktop.resources.filter((r) => r.failed).length} 个；页面错误 ${desktop.pageErrors.length} 条；应用错误标记 ${desktop.appErrors.length} 条；骨架残留=${desktop.visibleSkeleton}；启动占位残留=${desktop.bootStillPresent}`);
    lines.push("");
  }
  if (tablet) {
    lines.push("## 台站平板视口（768×1024，最低档）");
    lines.push("");
    lines.push(`- readableAt=${tablet.timing.readableAt} ms（≤${GATES.readableMaxMs}）；行 ${tablet.timing.finalRows}；脚本样式 wire=${tablet.bytes.scriptStyleWireKiB} KiB；CLS=${tablet.cls.totalExcludingInput}；表行位移=${tablet.cls.tableShiftCount}${tablet.interaction ? `；控件点击→反馈=${tablet.interaction.clickToFeedbackMs} ms` : ""}`);
    lines.push("");
  }
  lines.push("## 切换进入本路由（R3）");
  lines.push("");
  if (switches.length === 0) lines.push("- 无（本路由为首个路由）。");
  for (const c of switches) {
    lines.push(`- ${c.tierLabel}·${c.viewportLabel}：新增请求 ${c.newRequestCount}（≤${GATES.switchMaxNewRequests}）；可读完整用时 ${c.switchReadableMs ?? "—"} ms（≤${GATES.switchReadableMaxMs}）；空白/骨架回退=${c.blankOrSkeleton ? "是 ⛔" : "否 ✅"}；新资源：${c.newRequests.map((r) => `${roleLabel(r.role)}:${r.path.split("/").pop()}`).join("、") || "无"}`);
  }
  lines.push("");
  lines.push("## 本路由判定明细");
  lines.push("");
  for (const check of routeChecks) lines.push(`- ${check.passed ? "✅" : "⛔"} ${check.title}`);
  for (const c of switches) {
    lines.push(`- ${c.passedRequestLimit && c.passedTiming && !c.blankOrSkeleton ? "✅" : "⛔"} 切换账目 ${c.tierId}/${c.viewportId} → ${route.id}`);
  }
  lines.push("");
  return { id: route.id, path: route.path, title: route.title, verdict: verdict ? "pass" : "return", accountFile: `artifacts/accounts/routes/${route.id}.md`, checks: routeChecks.map((c) => ({ id: c.id, title: c.title, passed: c.passed, detail: c.detail })) };
}

function writeReports(state, gates) {
  for (const route of manifest.routes) {
    const account = buildRouteAccount(route, state, gates);
    state.routeVerdicts.push(account);
  }
  const resultsJson = {
    generatedAt: new Date().toISOString(),
    browserVersion: state.browserVersion,
    build: state.build,
    config: { tiers: tiersDoc.tiers, viewports: tiersDoc.viewports, gates, batchRows: BATCH_ROWS },
    gateSummary: { passed: gates.passed, failedCount: gates.failedCount, checks: gates.checks },
    routeVerdicts: state.routeVerdicts,
    runs: state.allRuns.map((r) => ({ runId: r.runId, scenario: r.scenario, routeId: r.routeId ?? null, tierId: r.tierId, viewportId: r.viewportId, dataset: r.dataset ?? null, timing: r.timing ?? null, bytes: r.bytes ?? null, cls: r.cls ? { total: r.cls.total, totalExcludingInput: r.cls.totalExcludingInput, tableShiftCount: r.cls.tableShiftCount, entryCount: r.cls.entryCount } : null, interaction: r.interaction ? { ok: r.interaction.ok, clickToFeedbackMs: r.interaction.clickToFeedbackMs, readableToFeedbackMs: r.interaction.readableToFeedbackMs } : null })),
    switchCases: state.switchCases,
    warmCls: state.warmCls.map((r) => ({ runId: r.runId, viewportId: r.viewportId, condition: r.condition, clsExcludingInput: r.clsExcludingInput, tableShiftCount: r.tableShiftCount })),
    scale: {
      scaleRuns: state.scale.scaleRuns.map((r) => ({ runId: r.runId, readableAt: r.timing.readableAt, cls: r.cls.totalExcludingInput, rows: r.timing.finalRows })),
      streamControlRuns: state.scale.streamControlRuns.map((r) => ({ runId: r.runId, readableAt: r.timing.readableAt })),
      switchCases: state.scale.switchCases,
    },
  };
  writeFileSync(resolve(ART, "audit-results.json"), JSON.stringify(resultsJson, null, 2));
  writeFileSync(resolve(ACCT_DIR, "route-accounts.json"), JSON.stringify({
    generatedAt: resultsJson.generatedAt,
    overallVerdict: gates.passed ? "pass" : "return",
    routes: state.routeVerdicts,
  }, null, 2));

  const ledgerLines = [];
  for (const run of state.allRuns) {
    ledgerLines.push(JSON.stringify({
      runId: run.runId, scenario: run.scenario, route: run.routeId ?? null, tier: run.tierId, viewport: run.viewportId,
      readableAt: run.timing?.readableAt ?? null, wireScriptStyleKiB: run.bytes?.scriptStyleWireKiB ?? null,
      cls: run.cls?.totalExcludingInput ?? null, tableShift: run.cls?.tableShiftCount ?? null,
      interactionMs: run.interaction?.clickToFeedbackMs ?? null,
      ok: run.navigationError == null && (run.appErrors?.length ?? 0) === 0,
    }));
  }
  for (const c of state.switchCases) ledgerLines.push(JSON.stringify({ kind: "switch", runId: c.runId, to: c.toRouteId, tier: c.tierId, viewport: c.viewportId, newRequests: c.newRequestCount, readableMs: c.switchReadableMs, passed: c.passedRequestLimit && c.passedTiming }));
  for (const c of state.scale.switchCases) ledgerLines.push(JSON.stringify({ kind: "scale-switch", runId: c.runId, to: c.toRouteId, newRequests: c.newRequestCount, passed: c.passedRequestLimit }));
  writeFileSync(resolve(ACCT_DIR, "ledger.jsonl"), ledgerLines.join("\n") + "\n");

  for (const route of manifest.routes) {
    const account = state.routeVerdicts.find((v) => v.id === route.id);
    writeFileSync(resolve(ROUTE_ACCT_DIR, `${route.id}.md`), renderRouteMarkdown(route, state, account));
  }
  writeFileSync(resolve(ART, "audit-summary.md"), buildSummaryMarkdown(state, gates));
  writeFileSync(resolve(ART, "verdict.json"), JSON.stringify({
    generatedAt: new Date().toISOString(),
    overall: gates.passed ? "PASS_RELEASE" : "RETURN_FIX",
    routeVerdicts: state.routeVerdicts.map((v) => ({ id: v.id, verdict: v.verdict })),
    failedChecks: gates.checks.filter((c) => !c.passed).map((c) => ({ id: c.id, title: c.title, detail: c.detail })),
  }, null, 2));
}

function buildSummaryMarkdown(state, gates) {
  const L = [];
  L.push("# 天文台排程前端 · 真实 Chromium 效能审计总账目");
  L.push("");
  L.push(`- 生成时间：${new Date().toISOString()}`);
  L.push(`- 浏览器：真实 Chromium ${state.browserVersion}（Playwright + CDP，本地启动）`);
  L.push(`- 构建对应：\`${state.build.indexHtml}\`；入口 \`${state.build.entry}\`；样式 \`${state.build.css}\`；构建时间 ${state.build.mtime}`);
  L.push(`- 网络档位：${tiersDoc.tiers.map((t) => `${t.id}（${t.kbpsDown}kbps/RTT${t.latencyMs}ms）`).join("、")}；最低档 \`${tiersDoc.gateTierId}\` 为判定档`);
  L.push(`- 视口：${tiersDoc.viewports.map((v) => `${v.id}=${v.width}×${v.height}`).join("、")}`);
  L.push(`- **总体裁定：${gates.passed ? "✅ 放行上线（PASS）" : "⛔ 退回继续收敛（RETURN）"}**（${gates.checks.length} 项判定中 ${gates.failedCount} 项未过）`);
  L.push("");
  L.push("## 逐路由裁定");
  L.push("");
  L.push("| 路由 | 路径 | 裁定 | 账目 |");
  L.push("| --- | --- | --- | --- |");
  for (const v of state.routeVerdicts) {
    L.push(`| ${v.title} | \`${v.path}\` | ${v.verdict === "pass" ? "✅ 放行" : "⛔ 退回"} | [route-${v.id}.md](accounts/routes/${v.id}.md) |`);
  }
  L.push("");
  L.push("## 业务要求逐条核对");
  L.push("");
  const groups = [
    ["R1", "要求1：最低档每条路由可读正文≤1.8s，且早于图表脚本与全量目录完成"],
    ["R2", "要求2：脚本样式传输≤260KB，首屏目标行≥95%"],
    ["R3", "要求3：路由切换新增请求≤2 且 1.2s 内正文完整"],
    ["R4", "要求4：控件正文后≤400ms 可点选并高亮"],
    ["R5", "要求5：冷/温 CLS≤0.05 且不发生在窗口表行位置"],
    ["R6", "要求6：时序/字节互换核算（硬边界 2.2s/300KB，控件与位移不放宽）"],
    ["R7", "要求7：三倍规模+大突发块时序≤1.4×、CLS≤0.07、切换请求界限不放宽"],
  ];
  for (const [prefix, title] of groups) {
    const groupChecks = gates.checks.filter((c) => c.id.startsWith(prefix));
    const failed = groupChecks.filter((c) => !c.passed);
    L.push(`### ${title} — ${failed.length === 0 ? "✅ 全部满足" : `⛔ ${failed.length} 项未过`}`);
    for (const c of groupChecks.slice(0, 40)) {
      L.push(`- ${c.passed ? "✅" : "⛔"} ${c.title}`);
    }
    if (groupChecks.length > 40) L.push(`- …其余 ${groupChecks.length - 40} 项见 \`artifacts/audit-results.json\``);
    L.push("");
  }
  L.push("## 关键实测数字（最低档 station-low / 桌面）");
  L.push("");
  L.push("| 路由 | readableAt(ms) | 95%覆盖(ms) | 渲染行 | 脚本样式 wire(KiB) | CLS(剔除输入) | 表行位移 | 控件反馈(ms) |");
  L.push("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |");
  for (const route of manifest.routes) {
    const run = state.primaryRuns.find((r) => r.routeId === route.id && r.tierId === "station-low" && r.viewportId === "desktop");
    if (!run) continue;
    L.push(`| ${route.title} | ${run.timing.readableAt ?? "—"} | ${run.timing.coverageAt ?? "—"} | ${run.timing.finalRows} | ${run.bytes.scriptStyleWireKiB} | ${run.cls.totalExcludingInput} | ${run.cls.tableShiftCount} | ${run.interaction?.clickToFeedbackMs ?? "—"} |`);
  }
  const scaleMedian = median(state.scale.scaleRuns.map((r) => r.timing.readableAt));
  const controlMedian = median(state.scale.streamControlRuns.map((r) => r.timing.readableAt));
  L.push(`| 三倍规模突发（3 次中位数） | ${round1(scaleMedian)} | — | 72 | — | ${Math.max(...state.scale.scaleRuns.map((r) => r.cls.totalExcludingInput))} | ${state.scale.scaleRuns.reduce((s, r) => s + r.cls.tableShiftCount, 0)} | ${state.scale.scaleRuns.find((r) => r.interaction)?.interaction.clickToFeedbackMs ?? "—"} |`);
  L.push(`| 基线流对照（2 次中位数） | ${round1(controlMedian)} | — | 24 | — | — | — | — |`);
  L.push("");
  L.push("## 账目可回看性与有界性");
  L.push("");
  L.push("- 每份路由账目由该次真实 Chromium 加载的 CDP 网络记录与页面 Performance 采集生成，原始记录存于 `artifacts/browser-runs/<runId>.json`，首屏截图存于 `artifacts/screenshots/`。");
  L.push("- `artifacts/accounts/ledger.jsonl` 每行一次运行/切换，总量=固定矩阵规模（路由数×视口×档位+切换+冷温+规模），不随异常路由数量增长；单条记录内资源表上限为该次加载的实际请求数（本构建每条路由≤10 个资源），CLS 明细截断 50 条。");
  L.push("- 复核入口：`npm run build && npm run audit`（自动启动本地静态服务与真实 Chromium）；或 `npm run serve` 后用 `runtime/fonts` 与缓存 Chromium 手工打开 `http://127.0.0.1:4319/windows`。");
  L.push("");
  L.push("## 度量定义（避免口径歧义）");
  L.push("");
  L.push("- `readableAt`：审计注入探针以 MutationObserver+rAF 检测到路由主表 ≥ 批次行数（windows/targets=8、charts=6、controls=6）且每行必填字段文本非空、控件存在的最早页面时钟时刻；与应用自报标记分离。");
  L.push("- `coverageAt`：≥ 样例首屏窗口行 95%（基线 23/24，规模 69/72）的时刻；行覆盖以首屏初始渲染 DOM 行计数（无虚拟滚动卸载、无隐藏表格），表格仅在固定高度滚动区内滚动。");
  L.push("- 字节：CDP `Network.loadingFinished.encodedDataLength`（实际传输 wire bytes，含 gzip）；同时记录 ResourceTiming 原始/解压字节与 dist 产物大小。");
  L.push("- CLS：`layout-shift` 条目 value 求和，主指标剔除 `hadRecentInput`；位置分类检查位移源节点是否位于 `#window-table` 内。");
  L.push("- 切换请求：以点击导航前 CDP 请求 ID 集合为基线，统计点击后新增请求；切换可读用时取导航点击事件时间戳到目标路由达到 95% 行阈值的页面时钟差。");
  L.push("");
  return L.join("\n");
}

function renderRouteMarkdown(route, state, account) {
  // account 由 buildRouteAccount 计算（verdict + 判定明细），markdown 仅负责呈现
  const desktop = state.primaryRuns.find((r) => r.routeId === route.id && r.tierId === "station-low" && r.viewportId === "desktop");
  const tablet = state.primaryRuns.find((r) => r.routeId === route.id && r.tierId === "station-low" && r.viewportId === "tablet");
  const switches = state.switchCases.filter((c) => c.toRouteId === route.id);
  const L = [];
  L.push(`# 路由账目 · ${route.title}（${route.path}）`);
  L.push("");
  L.push(`- 路由 ID：\`${route.id}\` · 入口形态：${route.entry === "eager" ? "首路由内联关键渲染（eager）" : "懒加载路由块（lazy chunk）"}`);
  L.push(`- 裁定条件：真实 Chromium ${state.browserVersion} · 最低带宽档 \`station-low\`（512 kbps / RTT 300 ms）· 桌面 1440×900，并测台站平板 768×1024`);
  L.push(`- 构建产物：\`dist/\`（Vite + TypeScript，零运行时第三方依赖）· 审计运行 ${state.runStartedAt}`);
  L.push(`- **逐路由裁定：${account.verdict === "pass" ? "✅ 放行（PASS）" : "⛔ 退回（RETURN）"}**`);
  L.push("");
  if (desktop) {
    L.push("## 首屏资源归属与字节分解（该次真实浏览器加载记录）");
    L.push("");
    L.push(`原始记录：\`artifacts/browser-runs/${desktop.runId}.json\` · 截图：\`${desktop.screenshot ?? "—"}\``);
    L.push("");
    L.push("| 归属 | 资源 | 类型 | 状态 | 传输字节(CDP) | 原始字节 | 完成相对正文(ms) | 相对文档完成(ms) | 退回/失败 |");
    L.push("| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |");
    for (const r of desktop.resources) {
      const name = (r.path.split("/").pop() || r.path).slice(0, 46);
      const rel = r.relativeToReadableMs == null ? "—" : (r.relativeToReadableMs >= 0 ? `+${r.relativeToReadableMs}` : `${r.relativeToReadableMs}`);
      L.push(`| ${roleLabel(r.role)} | \`${name}\` | ${r.type} | ${r.status ?? "—"} | ${r.wireBytes ?? "—"} | ${r.rawBytes ?? "—"} | ${rel} | ${r.endMsRelDoc ?? "—"} | ${r.failed ? `⚠️ ${r.failed}` : "无"} |`);
    }
    L.push("");
    L.push("**字节分解（浏览器实际下载记录；wire 为 gzip 后传输字节）**");
    L.push("");
    L.push(`- 文档 HTML：${desktop.bytes.documentWire} B（${desktop.bytes.documentWireKiB} KiB）`);
    L.push(`- 首屏脚本 + 样式合计：**${desktop.bytes.scriptStyleWire} B（${desktop.bytes.scriptStyleWireKiB} KiB）**；未压缩原始合计 ${desktop.bytes.scriptStyleRaw} B（${desktop.bytes.scriptStyleRawKiB} KiB）；判定上限 ${GATES.criticalScriptStyleBytes} B（260 KiB）`);
    L.push(`- 数据资源合计：${desktop.bytes.dataWire} B（归属见上表，不计入脚本样式上限）`);
    L.push("");
    L.push("## 呈现时序（页面 performance 时钟，ms 自导航起点）");
    L.push("");
    L.push(`- 首条可读文本 \`firstTextAt\`：${desktop.timing.firstTextAt ?? "—"} ms`);
    L.push(`- 首屏可读正文 \`readableAt\`（≥${desktop.timing.batchRows} 完整行+控件）：**${desktop.timing.readableAt ?? "—"} ms**（界限 ${GATES.readableMaxMs} ms）`);
    L.push(`- 95% 行覆盖 \`coverageAt\`（≥${desktop.timing.coverageRows} 行）：${desktop.timing.coverageAt ?? "—"} ms；最终 DOM 行 ${desktop.timing.finalRows}`);
    const chart = desktop.resources.find((r) => r.role === "chart-area-script");
    const catalog = desktop.resources.find((r) => r.role === "catalog-full-data");
    const orderOk = (res) => res?.rtEndMs != null && desktop.timing.readableAt != null && desktop.timing.readableAt < res.rtEndMs;
    L.push(`- 图表区脚本完成：${chart?.rtEndMs ?? "未加载"} ms —— 晚于正文：${orderOk(chart) ? "满足 ✅" : "不满足 ⛔"}`);
    L.push(`- 目标目录全量资源完成：${catalog?.rtEndMs ?? "未加载"} ms —— 晚于正文：${orderOk(catalog) ? "满足 ✅" : "不满足 ⛔"}`);
    L.push(`- 应用生命周期标记：${desktop.marks.map((m) => `${m.name}@${Math.round(m.at)}`).slice(0, 20).join("；")}`);
    L.push("");
    L.push("## 交互响应与布局位移");
    L.push("");
    if (desktop.interaction) {
      const ia = desktop.interaction;
      L.push(`- 真实输入交互：目标 \`${ia.target}\` → 选中 \`${ia.clickedId ?? "—"}\`；点击事件→高亮反馈 ${ia.clickToFeedbackMs ?? "—"} ms；正文里程碑→反馈 ${ia.readableToFeedbackMs ?? "—"} ms（界限 ${GATES.controlResponseMaxMs} ms）；判定 ${ia.ok ? "✅ 高亮反馈与标记均观测到" : `⛔ ${ia.reason}`}`);
    } else {
      L.push("- 本路由无 R4 控件交互项（控件响应证据见 `windows.md` 与 `controls.md`）。");
    }
    L.push(`- CLS（主指标剔除 hadRecentInput）：**${desktop.cls.totalExcludingInput}**（界限 ${GATES.clsMaxColdWarm}）；layout-shift 事件 ${desktop.cls.entryCount} 条；位移源落在 \`#window-table\` 行位置：**${desktop.cls.tableShiftCount}** 条`);
    if (desktop.cls.entries.length) {
      L.push("- 位移事件位置明细（最多 10 条）：");
      for (const entry of desktop.cls.entries.slice(0, 10)) {
        L.push(`  - value=${entry.value} startTime=${entry.startTime}ms inWindowTable=${entry.inWindowTable} sources=[${entry.descriptors.join(", ")}]${entry.hadRecentInput ? " hadRecentInput" : ""}`);
      }
    } else {
      L.push("- 未观测到任何 layout-shift 事件（固定高度滚动区、预留图表/控件尺寸、系统字体栈共同保证）。");
    }
    L.push("");
    L.push("## 退回/回退触发核对");
    L.push("");
    L.push(`- 网络失败请求：${desktop.resources.filter((r) => r.failed).length}；页面 pageerror：${desktop.pageErrors.length}；应用错误标记：${desktop.appErrors.length}`);
    L.push(`- 骨架占位残留 visibleSkeleton=${desktop.visibleSkeleton}；启动占位 #route-boot 残留=${desktop.bootStillPresent}；正文文本长度=${desktop.bodyTextLength}`);
    L.push("- 本账目由审计探针从真实加载记录生成；任何资源失败或正文未达阈值都会使该路由裁定为“退回”。");
    L.push("");
  }
  if (tablet) {
    L.push("## 台站平板视口（768×1024 · station-low）");
    L.push("");
    L.push(`- readableAt=${tablet.timing.readableAt} ms（≤${GATES.readableMaxMs}）；coverageAt=${tablet.timing.coverageAt}；渲染行=${tablet.timing.finalRows}；脚本样式 wire=${tablet.bytes.scriptStyleWireKiB} KiB；CLS=${tablet.cls.totalExcludingInput}；窗口表行位移=${tablet.cls.tableShiftCount}${tablet.interaction ? `；点击→反馈=${tablet.interaction.clickToFeedbackMs} ms` : ""}。`);
    L.push("");
  }
  const sweepForRoute = (state.sweepRuns ?? []).filter((r) => r.routeId === route.id);
  if (sweepForRoute.length) {
    L.push("## 各带宽档同类观测（桌面 1440×900，同一构建产物）");
    L.push("");
    L.push("| 档位 | 带宽/RTT | readableAt(ms) | 脚本样式 wire(KiB) | CLS | 表行位移 | 控件反馈(ms) |");
    L.push("| --- | --- | ---: | ---: | ---: | ---: | ---: |");
    const lowDesktop = state.primaryRuns.find((r) => r.routeId === route.id && r.tierId === "station-low" && r.viewportId === "desktop");
    if (lowDesktop) {
      L.push(`| station-low（判定档） | 512kbps/300ms | ${lowDesktop.timing.readableAt} | ${lowDesktop.bytes.scriptStyleWireKiB} | ${lowDesktop.cls.totalExcludingInput} | ${lowDesktop.cls.tableShiftCount} | ${lowDesktop.interaction?.clickToFeedbackMs ?? "—"} |`);
    }
    for (const run of sweepForRoute) {
      L.push(`| ${run.tierId} | ${run.tierLabel} | ${run.timing.readableAt} | ${run.bytes.scriptStyleWireKiB} | ${run.cls.totalExcludingInput} | ${run.cls.tableShiftCount} | ${run.interaction?.clickToFeedbackMs ?? "—"} |`);
    }
    L.push("");
  }
  L.push("## 切换进入本路由（要求3）");
  L.push("");
  if (switches.length === 0) L.push("- 本路由为首个路由 `/windows`，作为切换起点；其自身的次级切换账目见 `audit-summary.md` 与 ledger。");
  for (const c of switches) {
    L.push(`- ${c.tierLabel} · ${c.viewportLabel}：新增请求 **${c.newRequestCount}**（上限 ${GATES.switchMaxNewRequests}）；切换后可读完整用时 **${c.switchReadableMs ?? "—"} ms**（上限 ${GATES.switchReadableMaxMs}）；整页空白/骨架回退=${c.blankOrSkeleton ? "是 ⛔" : "否 ✅"}；新增资源：${c.newRequests.map((r) => `${roleLabel(r.role)} \`${(r.path || "").split("/").pop()}\``).join("、") || "无（命中缓存）"}。`);
  }
  L.push("");
  L.push("## 裁定依据明细");
  L.push("");
  for (const check of account.checks) L.push(`- ${check.passed ? "✅" : "⛔"} ${check.id} ${check.title}`);
  for (const c of switches) {
    L.push(`- ${c.passedRequestLimit && c.passedTiming && !c.blankOrSkeleton ? "✅" : "⛔"} 切换账目 ${c.tierId}/${c.viewportId} → ${route.id}`);
  }
  L.push("");
  return L.join("\n");
}

// ---------- 主流程 ----------
async function main() {
  prepareBrowserEnv();
  const executablePath = findChromiumExecutable();
  console.log(`[audit] chromium executable: ${executablePath ?? "playwright-default"}`);
  const server = startServer();
  await server.ready();
  console.log(`[audit] static server ready at ${server.baseUrl} (port ${AUDIT_PORT})`);

  const browser = await chromium.launch({
    headless: true,
    chromiumSandbox: false,
    ...(executablePath ? { executablePath } : {}),
    args: ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
  });
  const browserVersion = browser.version();
  console.log(`[audit] browser ${browserVersion}`);

  let gitSha = "unknown";
  try { gitSha = execSync("git rev-parse HEAD", { cwd: ROOT }).toString().trim().slice(0, 12); } catch { /* ignore */ }
  const indexHtml = readFileSync(resolve(ROOT, "dist/index.html"), "utf8");
  const entryMatch = indexHtml.match(/\/assets\/(index-[^"]+\.js)/);
  const cssMatch = indexHtml.match(/\/assets\/(style-[^"]+\.css)/);
  const build = {
    gitSha,
    indexHtml: "dist/index.html",
    entry: entryMatch?.[1] ?? "unknown",
    css: cssMatch?.[1] ?? "unknown",
    mtime: statSync(resolve(ROOT, "dist/index.html")).mtime.toISOString(),
  };

  const state = {
    browserVersion, build, runStartedAt: new Date().toISOString(),
    primaryRuns: [], sweepRuns: [], allRuns: [], switchCases: [], warmCls: [],
    scale: { scaleRuns: [], streamControlRuns: [], switchCases: [] },
    routeVerdicts: [],
  };

  try {
    if (PHASES.includes("primary")) {
      const routes = manifest.routes.filter((r) => ONLY.length === 0 || ONLY.includes(r.id));
      const viewportIds = VIEWPORTS_FILTER.length ? VIEWPORTS_FILTER : tiersDoc.viewports.map((v) => v.id);
      for (const route of routes) {
        for (const viewportId of viewportIds) {
          const run = await runRouteLoad(browser, {
            baseUrl: server.baseUrl, browserVersion,
            label: `primary-${route.id}-station-low-${viewportId}`, scenario: "primary-route",
            route, tierId: tiersDoc.gateTierId, viewportId,
            dataset: "baseline", doInteraction: true,
          });
          state.primaryRuns.push(run);
          state.allRuns.push(run);
          console.log(`[audit] primary ${route.id}/${viewportId}: readable=${run.timing.readableAt}ms rows=${run.timing.finalRows} wireJS/CSS=${run.bytes.scriptStyleWireKiB}KiB cls=${run.cls.totalExcludingInput} tableShift=${run.cls.tableShiftCount} ia=${run.interaction?.clickToFeedbackMs ?? "-"}ms`);
        }
      }
    }

    if (PHASES.includes("sweep") && ONLY.length === 0) {
      for (const tier of tiersDoc.tiers.filter((t) => t.id !== tiersDoc.gateTierId)) {
        for (const route of manifest.routes) {
          const run = await runRouteLoad(browser, {
            baseUrl: server.baseUrl, browserVersion,
            label: `sweep-${route.id}-${tier.id}-desktop`, scenario: "tier-sweep",
            route, tierId: tier.id, viewportId: "desktop",
            dataset: "baseline", doInteraction: route.id === "windows",
          });
          state.sweepRuns.push(run);
          state.allRuns.push(run);
          console.log(`[audit] sweep ${route.id}/${tier.id}: readable=${run.timing.readableAt}ms cls=${run.cls.totalExcludingInput}`);
        }
      }
    }

    if (PHASES.includes("switch") && ONLY.length === 0) {
      state.switchCases = await runSwitchMatrix(browser, server.baseUrl, browserVersion);
      for (const c of state.switchCases) console.log(`[audit] switch ${c.tierId}/${c.viewportId}->${c.toRouteId}: requests=${c.newRequestCount} readable=${c.switchReadableMs}ms ok=${c.passedRequestLimit && c.passedTiming}`);
    }

    if (PHASES.includes("warm") && ONLY.length === 0) {
      state.warmCls = await runWarmCls(browser, server.baseUrl, browserVersion);
      for (const r of state.warmCls) console.log(`[audit] cls ${r.viewportId}/${r.condition}: cls=${r.clsExcludingInput} tableShift=${r.tableShiftCount}`);
    }

    if (PHASES.includes("scale") && ONLY.length === 0 && process.env.SCALE !== "0") {
      state.scale = await runScaleScenario(browser, server.baseUrl, browserVersion);
      for (const r of state.scale.scaleRuns) state.allRuns.push(r);
      for (const r of state.scale.streamControlRuns) state.allRuns.push(r);
      const sm = median(state.scale.scaleRuns.map((r) => r.timing.readableAt));
      const cm = median(state.scale.streamControlRuns.map((r) => r.timing.readableAt));
      console.log(`[audit] scale median readable=${round1(sm)} control stream median=${round1(cm)} ratio=${sm && cm ? round1(sm / cm * 100) / 100 : "?"}`);
    }

    const gates = evaluateGates(state);
    if (PHASES.includes("reports")) {
      writeReports(state, gates);
      writeFileSync(resolve(ART, "server-events.jsonl"), server.events.map((e) => JSON.stringify(e)).join("\n") + "\n");
      console.log(`[audit] reports written. overall=${gates.passed ? "PASS" : "RETURN"} failed=${gates.failedCount}`);
      for (const check of gates.checks.filter((c) => !c.passed)) console.log(`  FAIL ${check.id}: ${check.title}`, JSON.stringify(check.detail));
    } else {
      console.log(`[audit] phases=${PHASES.join(",")} no reports generated`);
    }
  } finally {
    await browser.close().catch(() => {});
    server.stop();
  }
}

main().catch((error) => {
  console.error("[audit] fatal", error);
  process.exit(1);
});
