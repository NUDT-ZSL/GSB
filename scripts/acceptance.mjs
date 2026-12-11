import { execFileSync, spawn } from "node:child_process";
import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { chromium } from "playwright";

const root = resolve(import.meta.dirname, "..");
const port = Number(process.env.ACCEPT_PORT ?? 4300 + (process.pid % 700));
const baseUrl = `http://127.0.0.1:${port}`;
const chromePath =
  process.env.CHROME_PATH ??
  [
    "/home/liang/.cache/ms-playwright/chromium-1259/chrome-linux64/chrome",
    "/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome"
  ].find((candidate) => existsSync(candidate));
const browserLibs = "/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu";
const failures = [];
const checks = [];

const profiles = {
  normal: { latency: 8, downloadThroughput: 4_000_000, uploadThroughput: 1_500_000 },
  restricted: { latency: 160, downloadThroughput: 250_000, uploadThroughput: 100_000 }
};
const viewports = {
  desktop: { width: 1440, height: 900, hasTouch: false },
  tablet: { width: 1024, height: 768, hasTouch: true }
};
const scenarios = {
  empty: 0,
  single: 1,
  base: 2000,
  scale3x: 5998
};

function check(condition, message, details) {
  const passed = Boolean(condition);
  checks.push({ passed, message, details: details ?? null });
  if (!passed) {
    failures.push({ message, details: details ?? null });
    console.error(`FAIL: ${message}`, details ?? "");
  }
}

function percentile(values, ratio) {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * ratio) - 1))];
}

function rounded(value, digits = 2) {
  return Number(Number(value).toFixed(digits));
}

function browserEnv() {
  return {
    ...process.env,
    HOME: "/home/liang",
    XDG_DATA_HOME: "/home/liang/.local/share",
    LD_LIBRARY_PATH: existsSync(browserLibs)
      ? `${browserLibs}:${process.env.LD_LIBRARY_PATH ?? ""}`
      : process.env.LD_LIBRARY_PATH ?? ""
  };
}

async function launchBrowser() {
  if (!chromePath) throw new Error("Chromium executable not found; set CHROME_PATH");
  return chromium.launch({
    headless: true,
    executablePath: chromePath,
    env: browserEnv()
  });
}

function startServer() {
  const server = spawn(process.execPath, ["server.mjs", String(port)], {
    cwd: root,
    stdio: ["ignore", "pipe", "pipe"]
  });
  server.stdout.on("data", (chunk) => process.stdout.write(`[serve] ${chunk}`));
  server.stderr.on("data", (chunk) => process.stderr.write(`[serve] ${chunk}`));
  return server;
}

async function waitForServer() {
  const deadline = Date.now() + 8000;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${baseUrl}/health`);
      if (response.ok) return;
    } catch {
      // Server startup.
    }
    await new Promise((resolveDelay) => setTimeout(resolveDelay, 80));
  }
  throw new Error("static server did not start");
}

async function installProbes(page) {
  await page.addInitScript(() => {
    window.__gantryCls = 0;
    window.__gantryShiftSources = new Set();
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (entry.hadRecentInput) continue;
        window.__gantryCls += entry.value;
        for (const source of entry.sources ?? []) {
          const node = source.node;
          if (!node) continue;
          const owner = node.closest?.("tr.slot-row");
          if (owner) window.__gantryShiftSources.add(owner.dataset.rowId);
        }
      }
    }).observe({ type: "layout-shift", buffered: true });
  });
}

async function throttle(page, profile) {
  const session = await page.context().newCDPSession(page);
  await session.send("Network.enable");
  await session.send("Network.setCacheDisabled", { cacheDisabled: true });
  await session.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: profile.latency,
    downloadThroughput: profile.downloadThroughput,
    uploadThroughput: profile.uploadThroughput
  });
  return session;
}

async function openPage(browser, options) {
  const context = await browser.newContext({
    viewport: {
      width: viewports[options.viewport].width,
      height: viewports[options.viewport].height
    },
    hasTouch: viewports[options.viewport].hasTouch
  });
  const page = await context.newPage();
  await installProbes(page);
  const session = await throttle(page, profiles[options.link]);
  let bytes = 0;
  session.on("Network.dataReceived", (event) => {
    bytes += event.dataLength;
  });
  const startedAt = Date.now();
  await page.goto(
    `${baseUrl}/?scenario=${options.scenario}&network=${options.link}&viewport=${options.viewport}`,
    { waitUntil: "domcontentloaded" }
  );
  await page.waitForSelector('html[data-app-ready="true"]', { timeout: 15_000 });
  await page.waitForTimeout(100);
  return {
    context,
    page,
    bytes: () => bytes,
    wallMs: () => Date.now() - startedAt
  };
}

async function measureFirstScreen(browser, scenario, link, viewport) {
  const unit = await openPage(browser, { scenario, link, viewport });
  const data = await unit.page.evaluate((expected) => {
    const api = window.__GANTRY__;
    const state = api.getState();
    const metrics = api.getMetrics();
    const verify = api.verify();
    const firstVisible = api.getVisibleRows();
    return {
      state,
      metrics,
      verify,
      fcpMs: metrics.firstContentfulPaintMs,
      readyMs: metrics.readyMs,
      interactiveMs: metrics.interactiveMs,
      headerVisible: metrics.headerVisible,
      rows: state.renderedRowCount,
      expected,
      visibleRows: firstVisible.length,
      cls: window.__gantryCls,
      shiftedRows: window.__gantryShiftSources.size,
      shiftedRatio: window.__gantryShiftSources.size / Math.max(1, expected * 7 + 7)
    };
  }, scenarios[scenario]);
  await unit.context.close();
  const bytes = unit.bytes();
  const result = {
    scenario,
    link,
    viewport,
    bytes,
    wallMs: unit.wallMs(),
    ...data
  };
  check(result.fcpMs <= 2400, `${scenario}/${link}/${viewport} first present <= 2.4s`, result.fcpMs);
  check(result.interactiveMs <= 3200, `${scenario}/${link}/${viewport} interactive <= 3.2s`, result.interactiveMs);
  check(bytes <= 1.1 * 1024 * 1024, `${scenario}/${link}/${viewport} first-screen bytes <= 1.1 MiB`, bytes);
  check(result.headerVisible, `${scenario}/${link}/${viewport} header visible at ready`, result.headerVisible);
  check(result.rows === scenarios[scenario], `${scenario}/${link}/${viewport} semantic row count matches sample`, {
    rows: result.rows,
    expected: scenarios[scenario]
  });
  check(result.cls <= 0.05, `${scenario}/${link}/${viewport} CLS <= 0.05`, result.cls);
  check(result.shiftedRatio <= 0.12, `${scenario}/${link}/${viewport} shifted cells <= 12%`, result.shiftedRatio);
  check(result.verify.ok, `${scenario}/${link}/${viewport} group/status integrity`, result.verify);
  return result;
}

async function measureReflow(browser, scenario, viewport, link = "normal") {
  const unit = await openPage(browser, { scenario, link, viewport });
  const target = scenario === "scale3x" ? "A01-3000" : scenario === "single" ? "B02-0001" : "A01-1000";
  await unit.page.evaluate((id) => window.__GANTRY__.scrollToRow(id, "start"), target);
  await unit.page.waitForTimeout(120);
  const before = await unit.page.evaluate(() => ({
    scrollTop: document.querySelector("#table-scroll").scrollTop,
    visible: window.__GANTRY__.getVisibleRows()
  }));
  const weights = [400, 500, 600, 700];
  const widths = [75, 85, 100, 115];
  const durations = [];
  for (let round = 0; round < 3; round += 1) {
    for (const value of weights) {
      durations.push(
        (await unit.page.evaluate((weight) => window.__GANTRY__.setWeight(weight), value)).durationMs
      );
    }
    for (const value of widths) {
      durations.push(
        (await unit.page.evaluate((width) => window.__GANTRY__.setWidth(width), value)).durationMs
      );
    }
  }
  await unit.page.waitForTimeout(80);
  const after = await unit.page.evaluate(() => ({
    scrollTop: document.querySelector("#table-scroll").scrollTop,
    visible: window.__GANTRY__.getVisibleRows(),
    presets: window.__GANTRY__.getPresets(),
    state: window.__GANTRY__.getState()
  }));
  await unit.context.close();
  const p95 = percentile(durations, 0.95);
  const max = Math.max(...durations);
  const over420 = durations.filter((value) => value > 420).length;
  const result = {
    scenario,
    viewport,
    link,
    samples: durations.length,
    p95Ms: p95,
    maxMs: max,
    over420,
    over420Ratio: over420 / durations.length,
    weightPresets: after.presets.weight.length,
    widthPresets: after.presets.width.length,
    scrollBefore: before.scrollTop,
    scrollAfter: after.scrollTop,
    firstBefore: before.visible[0]?.id ?? null,
    firstAfter: after.visible[0]?.id ?? null,
    anchorKept:
      Math.abs(before.scrollTop - after.scrollTop) <= 1 &&
      before.visible[0]?.id === after.visible[0]?.id,
    durations
  };
  const p95Limit = viewport === "desktop" ? 180 : 420;
  check(p95 <= p95Limit, `${scenario}/${viewport} reflow p95 <= ${p95Limit}ms`, p95);
  check(max <= 900, `${scenario}/${viewport} reflow max <= 900ms`, max);
  check(result.over420Ratio <= 0.02, `${scenario}/${viewport} reflow >420ms <= 2%`, result.over420Ratio);
  check(result.weightPresets === 4 && result.widthPresets === 4, `${scenario}/${viewport} preset counts match manifest`, {
    weight: result.weightPresets,
    width: result.widthPresets
  });
  check(result.anchorKept, `${scenario}/${viewport} scroll anchor preserved through presets`, {
    before: result.firstBefore,
    after: result.firstAfter,
    scrollBefore: result.scrollBefore,
    scrollAfter: result.scrollAfter
  });
  return result;
}

async function measureRoundTrip(browser, scenario, viewport) {
  const unit = await openPage(browser, { scenario, link: "restricted", viewport });
  const target = scenario === "scale3x" ? "A01-3000" : scenario === "single" ? "B02-0001" : "A01-1000";
  await unit.page.evaluate((id) => window.__GANTRY__.scrollToRow(id, "start"), target);
  await unit.page.waitForTimeout(100);
  const before = await unit.page.evaluate(() => ({
    scrollTop: document.querySelector("#table-scroll").scrollTop,
    rows: window.__GANTRY__.getVisibleRows()
  }));
  await unit.page.locator(`tr[data-row-id="${target}"] .detail-button`).click();
  await unit.page.waitForSelector("#detail-panel.is-open");
  await unit.page.evaluate(async () => {
    await window.__GANTRY__.setWeight(600);
    await window.__GANTRY__.setWidth(85);
    await window.__GANTRY__.setWeight(700);
    await window.__GANTRY__.setWidth(115);
  });
  const open = await unit.page.evaluate(() => ({
    open: document.querySelector("#detail-panel").classList.contains("is-open"),
    box: document.querySelector("#detail-box-no").textContent,
    row: document.querySelector("#detail-panel").dataset.rowId
  }));
  await unit.page.locator("#detail-close").click();
  await unit.page.waitForTimeout(80);
  const after = await unit.page.evaluate(() => ({
    scrollTop: document.querySelector("#table-scroll").scrollTop,
    rows: window.__GANTRY__.getVisibleRows()
  }));
  await unit.context.close();
  let mismatches = 0;
  const max = Math.max(before.rows.length, after.rows.length);
  for (let index = 0; index < max; index += 1) {
    const left = before.rows[index];
    const right = after.rows[index];
    if (
      !left ||
      !right ||
      left.id !== right.id ||
      left.containerNo !== right.containerNo ||
      left.status !== right.status ||
      left.shipVoyage !== right.shipVoyage ||
      left.rowNo !== right.rowNo
    ) {
      mismatches += 1;
    }
  }
  const result = {
    scenario,
    viewport,
    open,
    visibleBefore: before.rows.length,
    visibleAfter: after.rows.length,
    scrollBefore: before.scrollTop,
    scrollAfter: after.scrollTop,
    mismatches,
    anchorKept:
      Math.abs(before.scrollTop - after.scrollTop) <= 1 &&
      before.rows[0]?.id === after.rows[0]?.id
  };
  check(result.open.open, `${scenario}/${viewport} detail panel opens`, result.open);
  check(mismatches === 0, `${scenario}/${viewport} detail round-trip visible content matches`, result);
  check(result.anchorKept, `${scenario}/${viewport} detail round-trip keeps scroll anchor`, result);
  return result;
}

async function measureGroups(browser) {
  const unit = await openPage(browser, { scenario: "scale3x", link: "normal", viewport: "desktop" });
  const result = await unit.page.evaluate(() => {
    const rows = window.__GANTRY__.getRows();
    const byId = new Map(rows.map((row) => [row.id, row]));
    const groups = window.__GANTRY__.getGroups();
    let statusMismatches = 0;
    let firstLastMismatches = 0;
    for (const zone of groups) {
      for (const status of zone.statuses) {
        if (status.count !== status.ids.length) statusMismatches += 1;
        for (const id of status.ids) {
          const row = byId.get(id);
          if (!row || row.zoneId !== zone.id || row.status !== status.status) statusMismatches += 1;
        }
        if (status.count > 0) {
          if (byId.get(status.ids[0])?.containerNo !== status.firstContainerNo) firstLastMismatches += 1;
          if (byId.get(status.ids.at(-1))?.containerNo !== status.lastContainerNo) firstLastMismatches += 1;
        }
      }
    }
    const emptyZone = groups.find((zone) => zone.id === "C03");
    return {
      total: rows.length,
      groupTotal: groups.reduce((sum, zone) => sum + zone.total, 0),
      statusSum: groups.reduce((sum, zone) => sum + zone.statusSum, 0),
      firstLastMismatches,
      statusMismatches,
      emptyZone: {
        id: emptyZone?.id,
        total: emptyZone?.total,
        statusSum: emptyZone?.statusSum,
        empty: emptyZone?.empty
      }
    };
  });
  await unit.context.close();
  check(result.total === result.groupTotal, "groups cover all box slots", result);
  check(result.statusSum === result.total, "status groups sum to all box slots", result);
  check(result.statusMismatches === 0, "status group membership is exact", result);
  check(result.firstLastMismatches === 0, "status group first/last box numbers are exact", result);
  check(
    result.emptyZone.total === 0 && result.emptyZone.statusSum === 0 && result.emptyZone.empty === true,
    "empty zone remains zero",
    result.emptyZone
  );
  return result;
}

async function measureContentConsistency(browser) {
  const unit = await openPage(browser, { scenario: "base", link: "normal", viewport: "desktop" });
  const ids = ["A01-0001", "A01-1740", "B02-0001", "D04-0259"];
  const base = await unit.page.evaluate((rowIds) => rowIds.map((id) => window.__GANTRY__.getRow(id)), ids);
  await unit.page.evaluate(() => window.__GANTRY__.setScenario("scale3x"));
  const triple = await unit.page.evaluate((rowIds) => rowIds.map((id) => window.__GANTRY__.getRow(id)), ids);
  await unit.context.close();
  let mismatches = 0;
  for (let index = 0; index < ids.length; index += 1) {
    const left = base[index];
    const right = triple[index];
    if (
      !left ||
      !right ||
      left.containerNo !== right.containerNo ||
      left.shipVoyage !== right.shipVoyage ||
      left.status !== right.status
    ) {
      mismatches += 1;
    }
  }
  check(mismatches === 0, "same slot text is stable from base to 3x", { mismatches, ids });
  return { mismatches, ids };
}

function rendererRssMiB() {
  const output = execFileSync("ps", ["-eo", "pid,rss,args"], { encoding: "utf8", maxBuffer: 32 * 1024 * 1024 });
  let peak = 0;
  for (const line of output.split("\n")) {
    if (!line.includes("--type=renderer")) continue;
    const match = line.trim().match(/^\d+\s+(\d+)/);
    if (match) peak = Math.max(peak, Number(match[1]));
  }
  return peak / 1024;
}

async function measureMemory(scenario) {
  const browser = await launchBrowser();
  const context = await browser.newContext({ viewport: viewports.desktop });
  const page = await context.newPage();
  await installProbes(page);
  await throttle(page, profiles.restricted);
  await page.goto(`${baseUrl}/?scenario=${scenario}&network=restricted&viewport=desktop`, {
    waitUntil: "domcontentloaded"
  });
  await page.waitForSelector('html[data-app-ready="true"]', { timeout: 15_000 });
  let peak = 0;
  for (let sample = 0; sample < 12; sample += 1) {
    await page.waitForTimeout(150);
    peak = Math.max(peak, rendererRssMiB());
  }
  const metrics = await page.evaluate(() => window.__GANTRY__.getMetrics());
  await context.close();
  await browser.close();
  const limit = metrics.firstContentfulPaintMs <= 1800 ? 360 : 280;
  const result = {
    scenario,
    firstContentfulPaintMs: metrics.firstContentfulPaintMs,
    peakRendererMiB: rounded(peak),
    limitMiB: limit,
    jsHeapMiB: rounded(metrics.memory.jsHeapMiB, 3)
  };
  check(
    result.peakRendererMiB <= limit,
    `${scenario} renderer RSS follows the applicable ${limit} MiB budget`,
    result
  );
  return result;
}

const server = startServer();
let browser;

try {
  await waitForServer();
  browser = await launchBrowser();
  const firstScreen = [];
  for (const link of ["restricted", "normal"]) {
    for (const viewport of ["desktop", "tablet"]) {
      for (const scenario of Object.keys(scenarios)) {
        firstScreen.push(await measureFirstScreen(browser, scenario, link, viewport));
      }
    }
  }

  const reflow = [];
  for (const scenario of ["base", "scale3x"]) {
    for (const viewport of ["desktop", "tablet"]) {
      reflow.push(await measureReflow(browser, scenario, viewport, "normal"));
    }
  }
  for (const viewport of ["desktop", "tablet"]) {
    reflow.push(await measureReflow(browser, "scale3x", viewport, "restricted"));
  }

  const roundTrip = [];
  for (const scenario of ["base", "scale3x"]) {
    for (const viewport of ["desktop", "tablet"]) {
      roundTrip.push(await measureRoundTrip(browser, scenario, viewport));
    }
  }

  const groups = await measureGroups(browser);
  const contentConsistency = await measureContentConsistency(browser);
  await browser.close();
  browser = null;

  const restrictedBase = firstScreen.find(
    (item) => item.scenario === "base" && item.link === "restricted" && item.viewport === "desktop"
  );
  const restrictedTriple = firstScreen.find(
    (item) => item.scenario === "scale3x" && item.link === "restricted" && item.viewport === "desktop"
  );
  const tabletBaseReflow = reflow.find(
    (item) => item.scenario === "base" && item.viewport === "tablet" && item.link === "normal"
  );
  const tabletTripleReflow = reflow.find(
    (item) => item.scenario === "scale3x" && item.viewport === "tablet" && item.link === "normal"
  );
  const fcpGrowth = restrictedTriple.fcpMs / restrictedBase.fcpMs;
  const reflowGrowth = tabletTripleReflow.p95Ms / tabletBaseReflow.p95Ms;
  check(fcpGrowth <= 1.8, "restricted first-present growth <= 1.8x", fcpGrowth);
  check(reflowGrowth <= 1.7, "tablet reflow p95 growth <= 1.7x", reflowGrowth);

  const memory = [await measureMemory("base"), await measureMemory("scale3x")];
  for (const item of firstScreen) {
    check(
      item.bytes <= (item.scenario === "scale3x" ? 1.8 * 1024 * 1024 : 1.1 * 1024 * 1024),
      `${item.scenario}/${item.link}/${item.viewport} scenario byte budget`,
      item.bytes
    );
  }

  const report = {
    generatedAt: new Date().toISOString(),
    build: {
      root,
      chromePath,
      port,
      version: "gantry-yard-workbench/v1"
    },
    firstScreen,
    reflow,
    roundTrip,
    groups,
    contentConsistency,
    memory,
    derived: {
      restrictedTripleFcpGrowth: fcpGrowth,
      tabletTripleReflowP95Growth: reflowGrowth
    },
    checks,
    failures,
    pass: failures.length === 0
  };
  mkdirSync(resolve(root, "artifacts"), { recursive: true });
  writeFileSync(resolve(root, "artifacts/acceptance-report.json"), `${JSON.stringify(report, null, 2)}\n`);
  writeFileSync(
    resolve(root, "artifacts/acceptance-summary.txt"),
    [
      `checks: ${checks.filter((item) => item.passed).length}/${checks.length} passed`,
      `restricted base FCP: ${rounded(restrictedBase.fcpMs)} ms`,
      `restricted 3x FCP: ${rounded(restrictedTriple.fcpMs)} ms (${rounded(fcpGrowth, 3)}x)`,
      `desktop reflow p95: ${rounded(
        reflow.find((item) => item.scenario === "base" && item.viewport === "desktop").p95Ms
      )} ms`,
      `tablet reflow p95: ${rounded(tabletBaseReflow.p95Ms)} ms`,
      `round-trip mismatches: ${roundTrip.reduce((sum, item) => sum + item.mismatches, 0)}`,
      `peak renderer RSS: ${Math.max(...memory.map((item) => item.peakRendererMiB))} MiB`,
      `result: ${failures.length === 0 ? "PASS" : "FAIL"}`
    ].join("\n") + "\n"
  );
  console.log(
    `acceptance: ${checks.filter((item) => item.passed).length}/${checks.length} checks passed; ` +
      `failures=${failures.length}; report=artifacts/acceptance-report.json`
  );
  if (failures.length) process.exitCode = 1;
} finally {
  if (browser) await browser.close().catch(() => {});
  server.kill("SIGTERM");
}
