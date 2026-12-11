import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const BASE_URL = "http://127.0.0.1:4173";
const KIB = 1024;
const INITIAL_BYTE_LIMIT = 900 * KIB;
const SWITCH_BYTE_LIMIT = 450 * KIB;
const REPEAT_BYTE_LIMIT = 200 * KIB;
const failures = [];
const report = {};

function check(condition, message, detail) {
  if (condition) return;
  const suffix = detail === undefined ? "" : ` (${JSON.stringify(detail)})`;
  failures.push(`${message}${suffix}`);
}

function p95(values) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((left, right) => left - right);
  return sorted[Math.max(0, Math.ceil(sorted.length * 0.95) - 1)];
}

function round(value) {
  return Math.round(value * 10) / 10;
}

function findChromium() {
  const explicit = process.env.CHROMIUM_PATH;
  if (explicit && existsSync(explicit)) return explicit;
  const roots = [
    "/usr/bin",
    "/usr/local/bin",
    "/home/liang/.cache/ms-playwright",
    path.join(process.env.HOME ?? "", ".cache", "ms-playwright"),
    "/home/liang/.feedback/runtime-home"
  ];
  const candidates = [];
  for (const root of roots) {
    if (!root || !existsSync(root)) continue;
    walk(root, 0, candidates);
  }
  const preferred = candidates
    .filter((candidate) => /(?:^|\/)(chrome|chromium)$/.test(candidate))
    .sort((left, right) => right.localeCompare(left, undefined, { numeric: true }));
  return preferred[0] ?? null;
}

function walk(directory, depth, output) {
  if (depth > 5) return;
  let entries;
  try {
    entries = readdirSync(directory, { withFileTypes: true });
  } catch {
    return;
  }
  for (const entry of entries) {
    const fullPath = path.join(directory, entry.name);
    if (entry.isDirectory()) {
      if (/^(chrome|chromium)(-|$)/.test(entry.name) || depth < 2) {
        walk(fullPath, depth + 1, output);
      }
    } else if (/^(chrome|chromium)$/.test(entry.name)) {
      try {
        if ((statSync(fullPath).mode & 0o111) !== 0) output.push(fullPath);
      } catch {
        // Ignore unreadable candidates.
      }
    }
  }
}

function prepareBrowserEnvironment() {
  if (process.env.LD_LIBRARY_PATH) return;
  const libraries = [
    "/home/liang/.local/chromium-libs/extracted/usr/lib/x86_64-linux-gnu",
    path.join(process.env.HOME ?? "", ".local", "chromium-libs", "extracted", "usr", "lib", "x86_64-linux-gnu")
  ].find((candidate) => existsSync(path.join(candidate, "libnss3.so")));
  if (libraries) process.env.LD_LIBRARY_PATH = libraries;
}

async function startServer() {
  const child = spawn(process.execPath, ["scripts/serve.mjs", "dist", "4173"], {
    cwd: ROOT,
    stdio: ["ignore", "pipe", "pipe"]
  });
  await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error("Timed out starting static server")), 8000);
    child.stdout.on("data", (chunk) => {
      if (String(chunk).includes("Static exhibit host")) {
        clearTimeout(timeout);
        resolve();
      }
    });
    child.once("exit", (code) => {
      clearTimeout(timeout);
      reject(new Error(`Static server exited early with code ${code}`));
    });
  });
  return child;
}

async function createPage(browser, options) {
  const context = await browser.newContext({
    viewport: options.viewport,
    hasTouch: options.hasTouch ?? false,
    deviceScaleFactor: options.deviceScaleFactor ?? 1,
    locale: "zh-CN"
  });
  const page = await context.newPage();
  if (options.mbps) {
    const cdp = await context.newCDPSession(page);
    await cdp.send("Network.enable");
    await cdp.send("Network.emulateNetworkConditions", {
      offline: false,
      latency: options.latencyMs ?? 100,
      downloadThroughput: Math.round((options.mbps * 1024 * 1024) / 8),
      uploadThroughput: Math.round((options.mbps * 1024 * 1024) / 32),
      connectionType: "cellular4g"
    });
  }
  return { context, page };
}

async function load(page, query, timeout = 12_000) {
  await page.goto(`${BASE_URL}/${query}`, { waitUntil: "domcontentloaded", timeout });
  await page.waitForFunction(
    () => document.querySelector("#exhibit")?.getAttribute("data-ready") === "true",
    null,
    { timeout }
  );
  await page.waitForFunction(() => document.fonts.status === "loaded", null, { timeout });
}

async function initialSnapshot(page) {
  return page.evaluate(() => {
    const navigation = performance.getEntriesByType("navigation")[0];
    const resources = performance.getEntriesByType("resource");
    const transferredBytes = Math.round(
      (navigation?.transferSize ?? 0)
      + resources.reduce((total, entry) => total + entry.transferSize, 0)
    );
    const metrics = globalThis.__EXHIBIT_METRICS__;
    const title = document.querySelector("#exhibit-title");
    const description = document.querySelector("#exhibit-description");
    const tags = document.querySelector("#era-tags");
    const hero = document.querySelector("#hero-image");
    const line = document.querySelector("#line-image");
    const inViewport = (element) => {
      if (!(element instanceof Element)) return false;
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return rect.width > 0
        && rect.height > 0
        && rect.top >= -1
        && rect.bottom <= innerHeight + 1
        && style.visibility !== "hidden"
        && style.display !== "none";
    };
    return {
      interactiveMs: Math.round((metrics?.interactiveAt ?? Number.POSITIVE_INFINITY) * 10) / 10,
      initialMetric: metrics?.initial ?? null,
      dataset: metrics?.dataset,
      transferredBytes,
      heroNaturalWidth: hero?.naturalWidth ?? 0,
      lineNaturalWidth: line?.naturalWidth ?? 0,
      title: title?.textContent ?? "",
      description: description?.textContent ?? "",
      tags: [...document.querySelectorAll("#era-tags li")].map((element) => element.textContent ?? ""),
      titleVisible: inViewport(title),
      descriptionVisible: inViewport(description),
      tagsVisible: inViewport(tags),
      fontsLoaded: document.fonts.status === "loaded",
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth,
      scrollHeight: document.documentElement.scrollHeight,
      innerHeight
    };
  });
}

async function clickAndWait(page, selector) {
  const before = await page.evaluate(
    () => document.querySelector("#exhibit")?.getAttribute("data-current-id") ?? ""
  );
  await page.locator(selector).click();
  await page.waitForFunction(
    ({ previous }) => {
      const exhibit = document.querySelector("#exhibit");
      return exhibit?.getAttribute("data-ready") === "true"
        && exhibit?.getAttribute("data-current-id") !== previous;
    },
    { previous: before },
    { timeout: 5000 }
  );
  return page.evaluate(() => {
    const metrics = globalThis.__EXHIBIT_METRICS__;
    return {
      id: document.querySelector("#exhibit")?.getAttribute("data-current-id") ?? "",
      metric: metrics.switches[metrics.switches.length - 1] ?? null
    };
  });
}

async function testInitialModes(browser) {
  const modes = [
    { name: "common-desktop", viewport: { width: 1440, height: 900 }, mbps: 8, hasTouch: false },
    { name: "common-touch", viewport: { width: 1024, height: 768 }, mbps: 8, hasTouch: true },
    { name: "limited-desktop", viewport: { width: 1440, height: 900 }, mbps: 1, hasTouch: false },
    { name: "limited-touch", viewport: { width: 1024, height: 768 }, mbps: 1, hasTouch: true },
    { name: "limited-phone", viewport: { width: 390, height: 844 }, mbps: 1, hasTouch: true }
  ];
  report.initialModes = {};
  for (const mode of modes) {
    const { context, page } = await createPage(browser, mode);
    try {
      await load(page, "?autoplay=0");
      const snapshot = await initialSnapshot(page);
      report.initialModes[mode.name] = snapshot;
      check(snapshot.interactiveMs <= 2500, `${mode.name}: first interactive time exceeds 2.5 s`, snapshot.interactiveMs);
      check(snapshot.transferredBytes <= INITIAL_BYTE_LIMIT, `${mode.name}: initial transferred bytes exceed 900 KiB`, snapshot.transferredBytes);
      check(snapshot.heroNaturalWidth >= 1600, `${mode.name}: hero image is not readable at interactive`, snapshot.heroNaturalWidth);
      check(snapshot.lineNaturalWidth >= 1600, `${mode.name}: line image failed at interactive`, snapshot.lineNaturalWidth);
      check(snapshot.title.length > 0, `${mode.name}: title is missing`);
      check(snapshot.description.length > 20, `${mode.name}: description is missing`);
      check(snapshot.tags.length > 0, `${mode.name}: era tags are missing`);
      check(snapshot.titleVisible, `${mode.name}: title is outside the initial viewport`);
      check(snapshot.descriptionVisible, `${mode.name}: description is outside the initial viewport`);
      check(snapshot.tagsVisible, `${mode.name}: era tags are outside the initial viewport`);
      check(snapshot.fontsLoaded, `${mode.name}: CJK fonts did not settle before interactive`);
      check(snapshot.scrollWidth <= snapshot.innerWidth, `${mode.name}: page has horizontal overflow`);
      check(snapshot.initialMetric?.failedHero === false, `${mode.name}: hero unexpectedly failed`);
      check(snapshot.initialMetric?.failedLine === false, `${mode.name}: line art unexpectedly failed`);
    } finally {
      await context.close();
    }
  }
}

async function testSwitchingAndRevisits(browser) {
  const { context, page } = await createPage(browser, {
    viewport: { width: 1024, height: 768 },
    hasTouch: true,
    mbps: 1
  });
  try {
    await load(page, "?autoplay=0");
    const metrics = [];
    const seen = new Set(["ex-001"]);
    for (let index = 0; index < 24; index += 1) {
      const result = await clickAndWait(page, index % 9 === 8 ? "#previous" : "#next");
      metrics.push(result.metric);
      seen.add(result.id);
    }
    const switchBytes = metrics.map((metric) => metric.bytes);
    const imageDelays = metrics.map((metric) => metric.firstImageMs);
    report.switching = {
      samples: metrics.length,
      maxBytes: Math.max(...switchBytes),
      p95FirstImageMs: round(p95(imageDelays))
    };
    check(Math.max(...switchBytes) <= SWITCH_BYTE_LIMIT, "switch bytes exceed 450 KiB", Math.max(...switchBytes));
    check(p95(imageDelays) <= 1200, "switch first-image p95 exceeds 1.2 s", p95(imageDelays));

    let repeatedBytes = 0;
    for (let index = 0; index < 12; index += 1) {
      const result = await clickAndWait(page, index % 2 === 0 ? "#next" : "#previous");
      const wasSeen = seen.has(result.id);
      if (wasSeen) repeatedBytes += result.metric.bytes;
      seen.add(result.id);
      if (wasSeen) {
        const cacheState = await page.evaluate(() => ({
          hero: document.querySelector("#hero-image")?.getAttribute("data-asset-from-cache"),
          line: document.querySelector("#line-image")?.getAttribute("data-asset-from-cache")
        }));
        check(cacheState.hero === "true", `revisit ${result.id}: hero was fetched again`, cacheState.hero);
        check(cacheState.line === "true", `revisit ${result.id}: line art was fetched again`, cacheState.line);
      }
    }
    report.revisits = { repeatedBytes, limit: REPEAT_BYTE_LIMIT };
    check(repeatedBytes <= REPEAT_BYTE_LIMIT, "repeated image bytes exceed 200 KiB", repeatedBytes);
  } finally {
    await context.close();
  }
}

function readBaseItems() {
  const dataRoot = path.join(ROOT, "public", "data", "base");
  const index = JSON.parse(readFileSync(path.join(dataRoot, "index.json"), "utf8"));
  const items = new Map([[index.first.id, index.first]]);
  for (const summary of index.items) {
    const relative = summary.fragment.split("?")[0];
    items.set(summary.id, JSON.parse(readFileSync(path.join(dataRoot, relative), "utf8")));
  }
  return { index, items, dataRoot };
}

async function testDataConsistency(browser) {
  const { items, dataRoot, index } = readBaseItems();
  const { context, page } = await createPage(browser, {
    viewport: { width: 1024, height: 768 },
    hasTouch: true,
    mbps: 8
  });
  let mismatches = 0;
  try {
    await load(page, "?autoplay=0");
    for (let position = 0; position < index.items.length; position += 1) {
      if (position > 0) await clickAndWait(page, "#next");
      const id = await page.evaluate(
        () => document.querySelector("#exhibit")?.getAttribute("data-current-id") ?? ""
      );
      const expected = items.get(id);
      if (!expected) {
        mismatches += 1;
        continue;
      }
      const actual = await page.evaluate(() => ({
        title: document.querySelector("#exhibit-title")?.textContent ?? "",
        accession: document.querySelector("#exhibit-accession")?.textContent ?? "",
        description: document.querySelector("#exhibit-description")?.textContent ?? "",
        tags: [...document.querySelectorAll("#era-tags li")].map((element) => element.textContent ?? ""),
        heroAlt: document.querySelector("#hero-image")?.getAttribute("alt") ?? "",
        lineAlt: document.querySelector("#line-image")?.getAttribute("alt") ?? "",
        heroSource: document.querySelector("#hero-image")?.getAttribute("data-source-src") ?? "",
        lineSource: document.querySelector("#line-image")?.getAttribute("data-source-src") ?? "",
        heroNaturalWidth: document.querySelector("#hero-image")?.naturalWidth ?? 0,
        lineNaturalWidth: document.querySelector("#line-image")?.naturalWidth ?? 0,
        heroFallbackHidden: document.querySelector("#hero-fallback")?.hidden ?? false,
        lineFallbackHidden: document.querySelector("#line-fallback")?.hidden ?? false,
        tagsHeight: document.querySelector("#era-tags")?.getBoundingClientRect().height ?? 0
      }));
      const expectedAccession = expected.accession ? `藏品编号 ${expected.accession}` : "";
      const expectedHeroSource = new URL(expected.hero.src, `${BASE_URL}/data/base/`).href;
      const expectedLineSource = new URL(expected.lineArt.src, `${BASE_URL}/data/base/`).href;
      const matches = actual.title === expected.title
        && actual.accession === expectedAccession
        && actual.description === expected.description
        && JSON.stringify(actual.tags) === JSON.stringify(expected.eraTags)
        && actual.heroAlt === expected.hero.alt
        && actual.lineAlt === expected.lineArt.alt
        && actual.heroSource === expectedHeroSource
        && actual.lineSource === expectedLineSource
        && actual.heroNaturalWidth >= expected.hero.width
        && actual.lineNaturalWidth >= expected.lineArt.width
        && actual.heroFallbackHidden
        && actual.lineFallbackHidden
        && actual.tagsHeight > 0;
      if (!matches) {
        mismatches += 1;
        console.error("Mismatch", id, { actual, expected });
      }
    }
    report.dataConsistency = { checked: index.items.length, mismatches };
    check(mismatches === 0, "exhibit data mismatches were found", mismatches);
  } finally {
    await context.close();
  }
}

async function testZoom(browser) {
  const { context, page } = await createPage(browser, {
    viewport: { width: 1024, height: 768 },
    hasTouch: true,
    mbps: 1
  });
  try {
    await load(page, "?autoplay=0");
    for (let sample = 0; sample < 12; sample += 1) {
      const previousCount = await page.evaluate(
        () => globalThis.__EXHIBIT_METRICS__.zoom.length
      );
      await page.locator("#hero-image").dblclick();
      await page.waitForFunction(
        (count) => globalThis.__EXHIBIT_METRICS__.zoom.length > count,
        previousCount,
        { timeout: 2000 }
      );
      const frameGap = await page.evaluate(() => new Promise((resolve) => {
        const start = performance.now();
        let last = start;
        let maximum = 0;
        const frame = (now) => {
          maximum = Math.max(maximum, now - last);
          last = now;
          if (now - start < 520) requestAnimationFrame(frame);
          else resolve(maximum);
        };
        requestAnimationFrame(frame);
      }));
      check(frameGap <= 500, "zoom produced a frame gap over 500 ms", frameGap);
      const overlay = await page.evaluate(() => ({
        open: globalThis.__EXHIBIT_ZOOM_OPEN__ === true,
        naturalWidth: document.querySelector("#zoom-image")?.naturalWidth ?? 0,
        rect: document.querySelector("#zoom-image")?.getBoundingClientRect().toJSON() ?? null
      }));
      check(overlay.open, "zoom overlay did not open");
      check(overlay.naturalWidth >= 1600, "zoom image is not decoded", overlay.naturalWidth);
      check((overlay.rect?.width ?? 0) > 100 && (overlay.rect?.height ?? 0) > 100, "zoom image disappeared");
      await page.locator("#zoom-close").click();
    }
    const latencies = await page.evaluate(
      () => globalThis.__EXHIBIT_METRICS__.zoom.map((sample) => sample.latencyMs)
    );
    report.zoom = {
      samples: latencies.length,
      p95LatencyMs: round(p95(latencies)),
      maxLatencyMs: round(Math.max(...latencies))
    };
    check(p95(latencies) <= 200, "zoom input latency p95 exceeds 200 ms", p95(latencies));
    check(Math.max(...latencies) <= 500, "zoom operation had a repaint gap over 500 ms", Math.max(...latencies));
  } finally {
    await context.close();
  }
}

async function testScale(browser, baseInteractiveMs) {
  const { context, page } = await createPage(browser, {
    viewport: { width: 1024, height: 768 },
    hasTouch: true,
    mbps: 1
  });
  try {
    await load(page, "?dataset=scale&autoplay=0");
    const initial = await initialSnapshot(page);
    const firstSwitch = await clickAndWait(page, "#next");
    for (let sample = 0; sample < 6; sample += 1) {
      const previousCount = await page.evaluate(() => globalThis.__EXHIBIT_METRICS__.zoom.length);
      await page.locator("#hero-image").dblclick();
      await page.waitForFunction(
        (count) => globalThis.__EXHIBIT_METRICS__.zoom.length > count,
        previousCount,
        { timeout: 2000 }
      );
      await page.locator("#zoom-close").click();
    }
    const zoomLatencies = await page.evaluate(
      () => globalThis.__EXHIBIT_METRICS__.zoom.map((sample) => sample.latencyMs)
    );
    report.scale = {
      initial,
      firstSwitch,
      zoomP95: round(p95(zoomLatencies))
    };
    const growth = initial.interactiveMs / baseInteractiveMs;
    check(initial.dataset === "scale", "scale dataset was not selected", initial.dataset);
    check(growth <= 1.5, "scale first-interactive growth exceeds 1.5x", growth);
    check(initial.transferredBytes <= INITIAL_BYTE_LIMIT, "scale initial bytes exceed 900 KiB", initial.transferredBytes);
    check(firstSwitch.metric.bytes <= SWITCH_BYTE_LIMIT, "scale switch bytes exceed 450 KiB", firstSwitch.metric.bytes);
    check(firstSwitch.metric.firstImageMs <= 1200, "scale first-image delay exceeds 1.2 s", firstSwitch.metric.firstImageMs);
    check(p95(zoomLatencies) <= 200, "scale zoom p95 exceeds 200 ms", p95(zoomLatencies));
  } finally {
    await context.close();
  }
}

async function testFailureRecovery(browser) {
  const { context, page } = await createPage(browser, {
    viewport: { width: 1024, height: 768 },
    hasTouch: true,
    mbps: 1
  });
  try {
    await page.route("**/media/*.svg*", async (route) => {
      const url = route.request().url();
      if (url.includes("/ex-001-") || url.includes("/ex-003-hero")) {
        await route.abort("failed");
      } else {
        await route.continue();
      }
    });
    await load(page, "?autoplay=0");
    const initial = await initialSnapshot(page);
    const failedState = await page.evaluate(() => ({
      heroFallback: !document.querySelector("#hero-fallback")?.hidden,
      lineFallback: !document.querySelector("#line-fallback")?.hidden,
      fallbackText: document.querySelector("#hero-fallback")?.textContent ?? "",
      description: document.querySelector("#exhibit-description")?.textContent ?? "",
      tags: [...document.querySelectorAll("#era-tags li")].map((element) => element.textContent ?? "")
    }));
    check(initial.interactiveMs <= 2500, "failure mode: first interactive time exceeds 2.5 s", initial.interactiveMs);
    check(initial.transferredBytes <= INITIAL_BYTE_LIMIT, "failure mode: initial bytes exceed 900 KiB", initial.transferredBytes);
    check(failedState.heroFallback, "failure mode: hero placeholder is missing");
    check(failedState.lineFallback, "failure mode: line placeholder is missing");
    check(failedState.fallbackText.includes("暂不可用"), "failure mode: placeholder is not recognizable", failedState.fallbackText);
    check(failedState.description.length > 20, "failure mode: description disappeared");
    check(failedState.tags.length > 0, "failure mode: era tags disappeared");

    const second = await clickAndWait(page, "#next");
    const secondState = await page.evaluate(() => ({
      ready: document.querySelector("#exhibit")?.getAttribute("data-ready"),
      heroFallback: !document.querySelector("#hero-fallback")?.hidden,
      heroWidth: document.querySelector("#hero-image")?.naturalWidth ?? 0
    }));
    check(second.metric.bytes <= SWITCH_BYTE_LIMIT, "failure mode: switch bytes exceed 450 KiB", second.metric.bytes);
    check(secondState.ready === "true" && !secondState.heroFallback && secondState.heroWidth >= 1600,
      "failure mode: navigable exhibit did not recover", secondState);

    const third = await clickAndWait(page, "#next");
    const thirdState = await page.evaluate(() => ({
      ready: document.querySelector("#exhibit")?.getAttribute("data-ready"),
      heroFallback: !document.querySelector("#hero-fallback")?.hidden,
      title: document.querySelector("#exhibit-title")?.textContent ?? "",
      tags: document.querySelectorAll("#era-tags li").length
    }));
    check(third.metric.bytes <= SWITCH_BYTE_LIMIT, "failure mode: partial switch bytes exceed 450 KiB", third.metric.bytes);
    check(thirdState.ready === "true" && thirdState.heroFallback, "failure mode: partial failure blocked interaction", thirdState);
    check(thirdState.title.length > 0 && thirdState.tags > 0, "failure mode: metadata disappeared on partial failure");

    await clickAndWait(page, "#next");
    await clickAndWait(page, "#previous");
    check(await page.evaluate(() => document.querySelector("#exhibit")?.getAttribute("data-ready") === "true"),
      "failure mode: page stopped navigating after a failed image");
    report.failureMode = { initial, second, third, failedState };
  } finally {
    await context.close();
  }
}

async function testLongRunMemory(browser) {
  const { context, page } = await createPage(browser, {
    viewport: { width: 1024, height: 768 },
    hasTouch: true,
    mbps: 8
  });
  try {
    await load(page, "?dataset=scale&autoplay=0");
    await page.evaluate(() => {
      if (typeof globalThis.gc === "function") globalThis.gc();
    });
    await page.waitForTimeout(150);
    const start = await page.evaluate(() => ({
      heap: performance.memory?.usedJSHeapSize ?? 0,
      nodes: document.getElementsByTagName("*").length
    }));
    const lateMetrics = [];
    for (let index = 0; index < 300; index += 1) {
      const result = await clickAndWait(page, "#next");
      if (index >= 240) lateMetrics.push(result.metric);
    }
    await page.evaluate(() => {
      if (typeof globalThis.gc === "function") globalThis.gc();
    });
    await page.waitForTimeout(150);
    const end = await page.evaluate(() => ({
      heap: performance.memory?.usedJSHeapSize ?? 0,
      nodes: document.getElementsByTagName("*").length
    }));
    const growthMiB = (end.heap - start.heap) / (1024 * 1024);
    report.longRun = {
      switches: 300,
      start,
      end,
      growthMiB: round(growthMiB),
      lateMaxBytes: Math.max(...lateMetrics.map((metric) => metric.bytes)),
      lateP95FirstImageMs: round(p95(lateMetrics.map((metric) => metric.firstImageMs)))
    };
    check(growthMiB <= 120, "long-run JS heap growth exceeds 120 MiB", growthMiB);
    check(end.nodes <= start.nodes + 20, "long-run DOM node count grew unexpectedly", { start, end });
    check(Math.max(...lateMetrics.map((metric) => metric.bytes)) <= SWITCH_BYTE_LIMIT,
      "long-run switch bytes exceed 450 KiB");
    check(p95(lateMetrics.map((metric) => metric.firstImageMs)) <= 1200,
      "long-run first-image p95 exceeds 1.2 s");
  } finally {
    await context.close();
  }
}

async function testAutoCarousel(browser) {
  const { context, page } = await createPage(browser, {
    viewport: { width: 1024, height: 768 },
    hasTouch: true,
    mbps: 8
  });
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  try {
    await load(page, "?dataset=scale&interval=300&autoplay=1");
    await page.waitForTimeout(8000);
    await page.waitForFunction(
      () => document.querySelector("#exhibit")?.getAttribute("data-ready") === "true",
      null,
      { timeout: 5000 }
    );
    const result = await page.evaluate(() => {
      const metrics = globalThis.__EXHIBIT_METRICS__;
      const latest = metrics.switches.slice(-20);
      return {
        ready: document.querySelector("#exhibit")?.getAttribute("data-ready"),
        switches: metrics.switches.length,
        lastReason: latest.at(-1)?.reason,
        maxBytes: Math.max(...latest.map((metric) => metric.bytes)),
        maxFirstImageMs: Math.max(...latest.map((metric) => metric.firstImageMs)),
        nodes: document.getElementsByTagName("*").length
      };
    });
    report.autoCarousel = { ...result, pageErrors };
    check(result.ready === "true", "auto carousel left the page non-interactive", result.ready);
    check(result.switches >= 10, "auto carousel did not advance", result.switches);
    check(result.lastReason === "auto", "auto carousel did not use the unattended path", result.lastReason);
    check(result.maxBytes <= SWITCH_BYTE_LIMIT, "auto carousel switch bytes exceed 450 KiB", result.maxBytes);
    check(result.maxFirstImageMs <= 1200, "auto carousel first-image delay exceeds 1.2 s", result.maxFirstImageMs);
    check(result.nodes <= 120, "auto carousel DOM node count grew unexpectedly", result.nodes);
    check(pageErrors.length === 0, "auto carousel raised page errors", pageErrors);
  } finally {
    await context.close();
  }
}

async function main() {
  prepareBrowserEnvironment();
  const executablePath = findChromium();
  assert(executablePath, "No Chromium executable found. Set CHROMIUM_PATH.");
  console.log(`Chromium: ${executablePath}`);
  const server = await startServer();
  let browser;
  try {
    browser = await chromium.launch({
      headless: true,
      executablePath,
      args: ["--js-flags=--expose-gc", "--enable-precise-memory-info"]
    });
    await testInitialModes(browser);
    const baseInteractive = report.initialModes["limited-touch"].interactiveMs;
    await testSwitchingAndRevisits(browser);
    await testDataConsistency(browser);
    await testZoom(browser);
    await testScale(browser, baseInteractive);
    await testFailureRecovery(browser);
    await testLongRunMemory(browser);
    await testAutoCarousel(browser);
  } finally {
    if (browser) await browser.close();
    server.kill("SIGTERM");
  }
  report.failures = failures;
  report.passed = failures.length === 0;
  await mkdir(path.join(ROOT, "artifacts"), { recursive: true });
  writeFileSync(
    path.join(ROOT, "artifacts", "acceptance-results.json"),
    `${JSON.stringify(report, null, 2)}\n`
  );
  console.log(JSON.stringify({
    passed: report.passed,
    initialModes: Object.fromEntries(
      Object.entries(report.initialModes).map(([name, result]) => [
        name,
        {
          interactiveMs: result.interactiveMs,
          transferredKiB: round(result.transferredBytes / KIB)
        }
      ])
    ),
    switching: report.switching,
    revisits: report.revisits,
    dataConsistency: report.dataConsistency,
    zoom: report.zoom,
    scale: {
      interactiveMs: report.scale.initial.interactiveMs,
      firstSwitchBytes: report.scale.firstSwitch.metric.bytes,
      firstImageMs: report.scale.firstSwitch.metric.firstImageMs
    },
    longRun: report.longRun,
    autoCarousel: report.autoCarousel,
    failures
  }, null, 2));
  if (failures.length > 0) process.exitCode = 1;
}

await main();
