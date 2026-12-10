import { spawn, execFileSync } from "node:child_process";
import { get as httpGet } from "node:http";
import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

export const projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
export const PORT = Number(process.env.ACCEPT_PORT ?? "4190");
export const BASE_URL = `http://127.0.0.1:${PORT}`;
export const CHROME_PATH = process.env.CHROME_PATH ??
  "/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome";

export const VIEWPORTS = {
  handheld: { width: 390, height: 844 },
  desktop: { width: 1440, height: 900 }
};

export const LINKS = {
  normal: { latencyMs: 8, downloadBytesPerSecond: 4_000_000, uploadBytesPerSecond: 1_000_000 },
  restricted: { latencyMs: 150, downloadBytesPerSecond: 220_000, uploadBytesPerSecond: 90_000 }
};

export const LIMITS = {
  strictBytesMiB: 1.2,
  relaxedBytesMiB: 1.5,
  normalReadyStrictMs: 2400,
  normalReadyRelaxedMs: 1900,
  restrictedReadyMs: 4600,
  recoveryInteractiveMs: 2500,
  filterP95StrictMs: 180,
  filterP95RelaxedMs: 240,
  interactionMaxMs: 800,
  baseRssStrictMiB: 420,
  baseRssRelaxedMiB: 280,
  largeRssMiB: 640,
  logMaxEntries: 2000,
  logMaxBytes: 8 * 1024 * 1024
};

export function browserEnvironment() {
  const fontHome = existsSync("/home/liang/.local/share/fonts") ? "/home/liang" : process.env.HOME;
  const libDir = "/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu";
  const ldLibraryPath = [libDir, process.env.LD_LIBRARY_PATH].filter(Boolean).join(":");
  return {
    ...process.env,
    HOME: fontHome,
    XDG_CACHE_HOME: `${fontHome}/.cache`,
    LD_LIBRARY_PATH: ldLibraryPath
  };
}

export async function startServer() {
  const server = spawn(process.execPath, ["scripts/server.mjs", `--port=${PORT}`, "--root=dist"], {
    cwd: projectRoot,
    env: browserEnvironment(),
    stdio: ["ignore", "pipe", "pipe"]
  });
  let logs = "";
  server.stdout?.on("data", (chunk) => { logs += chunk.toString(); });
  server.stderr?.on("data", (chunk) => { logs += chunk.toString(); });
  for (let attempt = 0; attempt < 100; attempt += 1) {
    const healthy = await new Promise((resolve) => {
      const request = httpGet({ host: "127.0.0.1", port: PORT, path: "/__health", timeout: 1000 }, (response) => {
        response.resume();
        response.on("end", () => resolve(response.statusCode === 200));
      });
      request.on("error", () => resolve(false));
      request.on("timeout", () => {
        request.destroy();
        resolve(false);
      });
    });
    if (healthy) return { server, logs: () => logs, stop: () => server.kill("SIGTERM") };
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  server.kill("SIGKILL");
  throw new Error(`static server did not become healthy:\n${logs}`);
}

export async function launchBrowser() {
  return chromium.launch({
    headless: true,
    executablePath: CHROME_PATH,
    env: browserEnvironment(),
    args: [
      "--no-sandbox",
      "--disable-dev-shm-usage",
      "--enable-precise-memory-info",
      "--js-flags=--expose-gc",
      "--no-proxy-server",
      "--disable-extensions",
      "--disable-background-networking",
      "--disable-background-timer-throttling",
      "--disable-renderer-backgrounding",
      "--disable-backgrounding-occluded-windows",
      "--disable-breakpad",
      "--disable-crash-reporter",
      "--disable-gpu",
      "--disable-software-rasterizer",
      "--no-first-run",
      "--no-default-browser-check",
      "--renderer-process-limit=1",
      "--disable-site-isolation-trials",
      "--disable-features=Translate,BackForwardCache,MediaRouter,OptimizationHints"
    ]
  });
}

export async function waitForAppReady(page, timeout = 20_000) {
  await page.waitForSelector('html[data-app-ready="true"]', { timeout });
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

export function percentile(samples, ratio) {
  if (samples.length === 0) return 0;
  const sorted = [...samples].sort((left, right) => left - right);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * ratio) - 1));
  return sorted[index] ?? 0;
}

export class RssSampler {
  constructor() {
    this.samples = [];
    this.timer = null;
  }

  start() {
    this.sample();
    this.timer = setInterval(() => this.sample(), 250);
    return this;
  }

  sample() {
    try {
      const output = execFileSync("ps", ["-eo", "pid,ppid,rss,args"], { encoding: "utf8" });
      let maxRendererKb = 0;
      let sumRendererKb = 0;
      let rendererCount = 0;
      for (const line of output.split("\n").slice(1)) {
        if (!line.includes(CHROME_PATH) || !line.includes("--type=renderer")) continue;
        const columns = line.trim().split(/\s+/);
        const rssKb = Number(columns[2]);
        if (!Number.isFinite(rssKb)) continue;
        rendererCount += 1;
        maxRendererKb = Math.max(maxRendererKb, rssKb);
        sumRendererKb += rssKb;
      }
      this.samples.push({ at: Date.now(), rendererCount, maxRendererKb, sumRendererKb });
    } catch {
      // ps is available in the target Linux environment; transient sampling errors are ignored.
    }
  }

  stop() {
    if (this.timer) clearInterval(this.timer);
    this.sample();
    const max = this.samples.reduce((peak, item) => Math.max(peak, item.maxRendererKb), 0);
    const sumPeak = this.samples.reduce((peak, item) => Math.max(peak, item.sumRendererKb), 0);
    return {
      peakRendererMiB: max / 1024,
      peakAllRenderersMiB: sumPeak / 1024,
      samples: this.samples.length
    };
  }
}

export async function measureFirstScreen(browser, { scenario, viewportName, linkName }) {
  const viewport = VIEWPORTS[viewportName];
  const link = LINKS[linkName];
  const context = await browser.newContext({ viewport, locale: "zh-CN" });
  const page = await context.newPage();
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(error.stack ?? error.message));

  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: link.latencyMs,
    downloadThroughput: link.downloadBytesPerSecond,
    uploadThroughput: link.uploadBytesPerSecond
  });

  let cdpReceivedBytes = 0;
  cdp.on("Network.dataReceived", (event) => { cdpReceivedBytes += event.dataLength; });

  const startedAt = Date.now();
  await page.goto(`${BASE_URL}/?scenario=${scenario}`, { waitUntil: "domcontentloaded", timeout: 25_000 });
  await waitForAppReady(page);
  const metrics = await page.evaluate(() => {
    const api = window.__SKI__;
    const audit = api.getAudit();
    const state = api.getState();
    const fcp = performance.getEntriesByName("first-contentful-paint")[0];
    return {
      readyMs: Number(document.documentElement.dataset.firstRenderAt),
      fcpMs: fcp?.startTime ?? null,
      audit,
      trailTotal: state.store.trails.length,
      liftTotal: state.store.lifts.length,
      initialAlertTotal: state.store.alerts.length,
      domTrailRows: document.querySelectorAll(".trail-row").length,
      domLiftCards: document.querySelectorAll(".lift-card").length,
      domAlertCards: document.querySelectorAll("[data-alert-id]").length,
      emptyVisible: !document.querySelector("#trail-empty")?.hidden,
      alertRegionVisible: Boolean(document.querySelector("#alert-list")?.offsetParent),
      swRegistered: document.documentElement.dataset.swRegistered ?? null
    };
  });
  const wallMs = Date.now() - startedAt;
  await context.close();
  return {
    scenario, viewport: viewportName, link: linkName, wallMs, cdpReceivedBytes, pageErrors,
    bytesMiB: metrics.audit.firstScreenTransferBytes / (1024 * 1024),
    transferBytes: metrics.audit.firstScreenTransferBytes,
    unnecessaryBytes: metrics.audit.unnecessaryBeforeDisconnectBytes,
    unnecessaryRatio: metrics.audit.unnecessaryRatio,
    unknownResourceCount: metrics.audit.unknownCategoryCount,
    resources: metrics.audit.records,
    ...metrics
  };
}

export function readRecoveryBundle(scenario) {
  return JSON.parse(
    // Dynamic import is avoided because the acceptance script is already ESM.
    require_read_file(join(projectRoot, "public", "data", scenario, "recovery.json"))
  );
}

import { readFileSync } from "node:fs";
function require_read_file(path) {
  return readFileSync(path, "utf8");
}
