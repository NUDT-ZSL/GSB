import { promises as fs } from "node:fs";
import path from "node:path";
import { NetworkObserver, collectResourceTiming } from "./network-observer.mjs";

export const DEFAULT_NETWORK = {
  offline: false,
  latency: 200,
  downloadThroughput: Math.round((1 * 1_000_000) / 8),
  uploadThroughput: Math.round((1 * 1_000_000) / 8),
};

export const DEFAULT_VIEWPORT = { width: 1440, height: 900 };

const CLS_INIT_SCRIPT = `
(() => {
  window.__CLS__ = [];
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (!entry.hadRecentInput) {
          window.__CLS__.push({ value: entry.value, startTime: Number(entry.startTime.toFixed(3)) });
        }
      }
    }).observe({ type: 'layout-shift', buffered: true });
  } catch (error) {
    window.__CLS_OBSERVER_ERROR__ = String(error);
  }
})();
`;

export async function createAuditContext(browser, viewport = DEFAULT_VIEWPORT) {
  const context = await browser.newContext({
    viewport,
    deviceScaleFactor: 1,
    locale: "zh-CN",
    colorScheme: "light",
  });
  await context.addInitScript(CLS_INIT_SCRIPT);
  return context;
}

async function collectGeometry(page) {
  return page.evaluate(() => {
    const rectOf = (selector) => {
      const element = document.querySelector(selector);
      if (!element) return null;
      const rect = element.getBoundingClientRect();
      return {
        x: Number(rect.x.toFixed(2)),
        y: Number(rect.y.toFixed(2)),
        width: Number(rect.width.toFixed(2)),
        height: Number(rect.height.toFixed(2)),
      };
    };
    return {
      viewport: { width: window.innerWidth, height: window.innerHeight },
      domText: {
        profileVersion: document.querySelector("#profile-version")?.textContent?.trim() ?? null,
        legendVersion: document.querySelector("#legend-version")?.textContent?.trim() ?? null,
        legendStatus: document.querySelector("#legend-status")?.textContent?.trim() ?? null,
        annotationCount: document.querySelector("#annotation-count")?.textContent?.trim() ?? null,
      },
      profileVersion: rectOf("#profile-version"),
      legendVersion: rectOf("#legend-version"),
      legendBar: rectOf(".legend-bar"),
      legendFrame: rectOf(".legend-frame"),
      toolbar: rectOf(".toolbar"),
      mapRegion: rectOf(".map-region"),
      mapStage: rectOf("#map-stage"),
      tileGrid: rectOf("#tile-grid"),
      legendImage: rectOf("#legend-strip"),
      zoomIn: rectOf("#zoom-in"),
      zoomOut: rectOf("#zoom-out"),
      reset: rectOf("#zoom-reset"),
      annotationsButton: rectOf("#toggle-annotations"),
    };
  });
}

export async function runVisit(context, options) {
  const {
    baseUrl,
    urlPath = "/index.html",
    sequenceId,
    phase,
    network = DEFAULT_NETWORK,
    settleMs = 1000,
    readyTimeoutMs = 20000,
    navigationTimeoutMs = 30000,
    screenshotPath = null,
    waitForAuditApi = true,
  } = options;

  const page = await context.newPage();
  const consoleErrors = [];
  const consoleMessages = [];
  page.on("console", (message) => {
    const entry = { type: message.type(), text: message.text() };
    consoleMessages.push(entry);
    if (message.type() === "error") consoleErrors.push(message.text());
  });
  page.on("pageerror", (error) => consoleErrors.push(String(error)));

  const cdp = await context.newCDPSession(page);
  const observer = new NetworkObserver(cdp);
  await observer.attach();
  await cdp.send("Network.emulateNetworkConditions", network);

  const url = `${baseUrl}${urlPath}`;
  const startedAtIso = new Date().toISOString();
  const startedAtMs = Date.now();
  let navigationError = null;

  try {
    await page.goto(url, { waitUntil: "load", timeout: navigationTimeoutMs });
    if (waitForAuditApi) {
      await page.waitForFunction(
        () => Boolean(window.__PROFILE_AUDIT__ && window.__PROFILE_AUDIT__.ready === true),
        { timeout: readyTimeoutMs },
      );
    }
  } catch (error) {
    navigationError = error instanceof Error ? error.message : String(error);
  }

  if (settleMs > 0) await page.waitForTimeout(settleMs);

  let audit = null;
  let clsEntries = [];
  let clsObserverError = null;
  let geometry = null;
  let timingData = null;

  try {
    audit = await page.evaluate(() => {
      const api = window.__PROFILE_AUDIT__;
      return api && typeof api.getSnapshot === "function" ? api.getSnapshot() : null;
    });
    clsEntries = await page.evaluate(() => window.__CLS__ ?? []);
    clsObserverError = await page.evaluate(() => window.__CLS_OBSERVER_ERROR__ ?? null);
    geometry = await collectGeometry(page);
    timingData = await collectResourceTiming(page);
  } catch (error) {
    navigationError = navigationError || (error instanceof Error ? error.message : String(error));
  }

  if (screenshotPath) {
    try {
      await fs.mkdir(path.dirname(screenshotPath), { recursive: true });
      await page.screenshot({ path: screenshotPath, fullPage: false });
    } catch (error) {
      consoleErrors.push(`screenshot failed: ${error instanceof Error ? error.message : String(error)}`);
    }
  }

  const records = observer.finalize(
    timingData?.resources ?? [],
    timingData?.timeOrigin ?? null,
    timingData?.navigation ?? null,
  );
  await observer.detach();
  await cdp.detach().catch(() => undefined);
  await page.close().catch(() => undefined);

  const clsTotal = Number(clsEntries.reduce((sum, entry) => sum + Number(entry.value || 0), 0).toFixed(6));
  return {
    sequenceId,
    phase,
    url,
    startedAtIso,
    durationMs: Date.now() - startedAtMs,
    ok: !navigationError && (!audit || audit.errors.length === 0),
    navigationError,
    audit,
    clsEntries,
    clsTotal,
    clsObserverError,
    geometry,
    navigationTiming: {
      timeOrigin: timingData?.timeOrigin ?? null,
      navigationStartRelativeMs: timingData?.navigationStartRelativeMs ?? null,
    },
    records,
    consoleErrors,
    consoleMessageCount: consoleMessages.length,
    screenshotPath,
  };
}
