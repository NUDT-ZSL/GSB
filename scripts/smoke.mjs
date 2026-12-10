import { existsSync } from "node:fs";
import { chromium } from "playwright-core";

const chromePath = process.env.CHROME_PATH ?? "/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome";
const browserLibs = "/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu";
const fontHome = existsSync("/home/liang/.local/share/fonts") ? "/home/liang" : process.env.HOME;
const env = {
  ...process.env,
  HOME: fontHome,
  XDG_CACHE_HOME: `${fontHome}/.cache`,
  LD_LIBRARY_PATH: `${browserLibs}${process.env.LD_LIBRARY_PATH ? `:${process.env.LD_LIBRARY_PATH}` : ""}`
};
const scenario = process.env.SCENARIO ?? "edge";
const url = process.env.BASE_URL ?? `http://127.0.0.1:4188/?scenario=${scenario}`;
const viewportName = process.env.VIEWPORT ?? "desktop";
const viewport = viewportName === "handheld"
  ? { width: 390, height: 844 }
  : { width: 1440, height: 900 };

const browser = await chromium.launch({
  headless: true,
  executablePath: chromePath,
  env,
  args: ["--no-sandbox", "--disable-dev-shm-usage", "--enable-precise-memory-info", "--no-proxy-server"]
});
const context = await browser.newContext({ viewport });
const page = await context.newPage();
const consoleMessages = [];
page.on("console", (message) => consoleMessages.push(`${message.type()}: ${message.text()}`));
page.on("pageerror", (error) => consoleMessages.push(`pageerror: ${error.stack ?? error.message}`));

const started = Date.now();
await page.goto(url, { waitUntil: "domcontentloaded", timeout: 15_000 });
await page.waitForSelector('html[data-app-ready="true"]', { timeout: 15_000 });
await page.waitForTimeout(700);
const result = await page.evaluate(() => {
  const api = window.__SKI__;
  const state = api.getState();
  const audit = api.getAudit();
  const consistency = api.getConsistency();
  return {
    readyAt: Number(document.documentElement.dataset.firstRenderAt),
    elapsedWall: Date.now(),
    htmlReady: document.documentElement.dataset.appReady,
    sw: document.documentElement.dataset.swRegistered ?? null,
    state: {
      connection: state.state,
      revision: state.revision,
      lastSuccessAt: state.lastSuccessAt,
      filters: state.filters,
      expandedId: state.expandedId,
      trails: state.store.trails.length,
      lifts: state.store.lifts.length,
      alerts: state.store.alerts.length,
      logs: state.logs.length,
      attributionIssues: state.store.attributionIssues
    },
    dom: {
      rows: document.querySelectorAll(".trail-row").length,
      liftCards: document.querySelectorAll(".lift-card").length,
      alertCards: document.querySelectorAll("[data-alert-id]").length,
      conclusions: document.querySelectorAll(".conclusion").length,
      longLength: document.querySelector(".alert-description")?.textContent?.length ?? 0
    },
    audit: {
      readyAtMs: audit.readyAtMs,
      firstScreenTransferBytes: audit.firstScreenTransferBytes,
      firstScreenBytes: audit.firstScreenBytes,
      unnecessaryBytes: audit.unnecessaryBeforeDisconnectBytes,
      unknown: audit.unknownCategoryCount,
      records: audit.records.map((record) => ({ name: record.name, category: record.category, transfer: record.transferSize, start: record.startTime }))
    },
    consistency
  };
});
console.log(JSON.stringify({ wallMs: Date.now() - started, ...result, consoleMessages }, null, 2));
await page.screenshot({ path: `/tmp/ski-smoke-${scenario}-${viewportName}.png`, fullPage: false });
await context.close();
await browser.close();
