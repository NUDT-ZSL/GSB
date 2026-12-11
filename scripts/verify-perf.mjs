import { chromium } from "playwright-core";

const executablePath =
  process.env.CHROMIUM_PATH ||
  "/home/liang/.cache/ms-playwright/chromium-1259/chrome-linux64/chrome";
const baseUrl = process.env.ARCHIVE_URL || "http://127.0.0.1:4173/";
const restrictedThroughputKib =
  Number(process.env.RESTRICTED_THROUGHPUT_KIB || 128) * 1024;

const browser = await chromium.launch({
  executablePath,
  headless: true,
  args: ["--enable-precise-memory-info"],
});

const initScript = () => {
  window.__archiveMetrics = { longTasks: [] };
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        window.__archiveMetrics.longTasks.push({
          start: entry.startTime,
          duration: entry.duration,
        });
      }
    }).observe({ type: "longtask", buffered: true });
  } catch {
    // Long-task observation is not available in every Chromium build.
  }

  const markReady = () => {
    const card = document.querySelector(".sample-card");
    const description = card?.querySelector(".sample-description");
    if (card && description?.textContent?.trim() && !window.__archiveMetrics.recognizableAt) {
      window.__archiveMetrics.recognizableAt = performance.now();
      document.documentElement.dataset.measurable = "true";
    }
  };

  new MutationObserver(markReady).observe(document, {
    childList: true,
    subtree: true,
    characterData: true,
  });
};

async function runCase({
  label,
  width,
  height,
  suffix = "",
  latency = 0,
  throughput = -1,
  blockImages = false,
}) {
  const context = await browser.newContext({ viewport: { width, height } });
  await context.addInitScript(initScript);
  const page = await context.newPage();
  const responses = [];
  const errors = [];

  page.on("response", (response) => {
    const request = response.request();
    if (request.resourceType() === "script" || request.resourceType() === "stylesheet") {
      responses.push({
        type: request.resourceType(),
        url: response.url(),
        status: response.status(),
        headers: response.headers(),
      });
    }
  });
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });

  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
  if (latency || throughput > 0) {
    await cdp.send("Network.emulateNetworkConditions", {
      offline: false,
      latency,
      downloadThroughput: throughput,
      uploadThroughput: Math.max(32 * 1024, Math.round(throughput * 0.35)),
      connectionType: "cellular3g",
    });
  }

  if (blockImages) {
    await page.route("**/images/*.svg", (route) => route.abort("timedout"));
  }

  await page.goto(`${baseUrl}${suffix}`, {
    waitUntil: "domcontentloaded",
    timeout: 30_000,
  });
  await page.waitForSelector(".sample-card", { state: "attached" });
  await page.waitForFunction(
    () =>
      Boolean(
        document.querySelector(".sample-card .sample-description")?.textContent?.trim(),
      ),
    null,
    { timeout: 30_000 },
  );
  await page.waitForFunction(
    () => window.__archiveMetrics?.recognizableAt,
    null,
    { timeout: 30_000 },
  );
  await page.waitForTimeout(120);

  const metrics = await page.evaluate(() => {
    const nav = performance.getEntriesByType("navigation")[0];
    const paint = performance.getEntriesByType("paint");
    const resources = performance.getEntriesByType("resource");
    const scriptsStyles = resources.filter((entry) =>
      /\.(?:js|css)(?:\?|$)/.test(entry.name),
    );
    const firstPaint = paint.find((entry) => entry.name === "first-contentful-paint");
    const cards = [...document.querySelectorAll(".sample-card")];
    const firstCard = cards[0];
    const firstRect = firstCard?.getBoundingClientRect();
    const firstDescription = firstCard?.querySelector(".sample-description");
    const firstDescriptionRect = firstDescription?.getBoundingClientRect();

    return {
      recognizableAt: window.__archiveMetrics.recognizableAt,
      fcp: firstPaint?.startTime ?? null,
      domContentLoaded: nav?.domContentLoadedEventEnd ?? null,
      loadEvent: nav?.loadEventEnd ?? null,
      scriptStyleEncodedBytes: scriptsStyles.reduce(
        (total, entry) => total + (entry.encodedBodySize || entry.transferSize || 0),
        0,
      ),
      scriptStyleTransferBytes: scriptsStyles.reduce(
        (total, entry) => total + (entry.transferSize || 0),
        0,
      ),
      scriptStyleResources: scriptsStyles.map((entry) => ({
        name: entry.name.split("/").at(-1),
        encodedBodySize: entry.encodedBodySize,
        transferSize: entry.transferSize,
      })),
      cards: cards.length,
      firstCardVisibleInViewport: Boolean(
        firstRect &&
          firstDescriptionRect &&
          firstRect.top < innerHeight &&
          firstRect.bottom > 0 &&
          firstDescriptionRect.bottom > 0,
      ),
      firstCardTextLength:
        firstDescription?.textContent?.trim().length ?? 0,
      firstScreenLongTaskMax: Math.max(
        0,
        ...window.__archiveMetrics.longTasks
          .filter((entry) => entry.start < 3000)
          .map((entry) => entry.duration),
      ),
      longTasks: window.__archiveMetrics.longTasks.slice(0, 10),
      jsHeapBytes: performance.memory?.usedJSHeapSize ?? null,
      domNodes: document.getElementsByTagName("*").length,
    };
  });

  const clickMetrics = await page.evaluate(async () => {
    const cards = [...document.querySelectorAll(".sample-card")].slice(0, 24);
    const samples = [];

    for (const card of cards) {
      card.scrollIntoView({ block: "center", behavior: "instant" });
      await new Promise((resolve) => requestAnimationFrame(resolve));
      const start = performance.now();
      card.click();
      await new Promise((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(resolve)),
      );
      const extra = card.querySelector(".card-extra");
      const complete =
        !extra?.hidden &&
        extra.textContent.trim().length > 0 &&
        extra.getBoundingClientRect().height > 0;
      samples.push({ duration: performance.now() - start, complete });
      card.click();
      await new Promise((resolve) => requestAnimationFrame(resolve));
    }

    const sorted = samples.map((sample) => sample.duration).sort((a, b) => a - b);
    return {
      count: samples.length,
      p95: sorted[Math.ceil(sorted.length * 0.95) - 1] ?? 0,
      max: sorted.at(-1) ?? 0,
      allComplete: samples.every((sample) => sample.complete),
    };
  });

  await page.evaluate(() => window.scrollTo(0, innerHeight * 2.2));
  await page.waitForTimeout(250);
  const afterScroll = await page.evaluate(() => {
    const viewportCards = [...document.querySelectorAll(".sample-card")].filter(
      (card) => {
        const rect = card.getBoundingClientRect();
        return rect.bottom > 0 && rect.top < innerHeight;
      },
    );
    return {
      visibleCards: viewportCards.length,
      allReadable: viewportCards.every((card) => {
        const description = card.querySelector(".sample-description");
        if (!description) return false;
        const style = getComputedStyle(description);
        return (
          description.textContent.trim().length > 100 &&
          style.webkitLineClamp === "none" &&
          style.overflowY !== "hidden"
        );
      }),
      longTaskMax: Math.max(
        0,
        ...window.__archiveMetrics.longTasks.map((entry) => entry.duration),
      ),
    };
  });

  const result = {
    label,
    width,
    metrics,
    clickMetrics,
    afterScroll,
    responseStatuses: responses.map((response) => response.status),
    errors,
  };

  await context.close();
  return result;
}

const station = await runCase({
  label: "station-base",
  width: 1440,
  height: 1000,
});
const stationTriple = await runCase({
  label: "station-triple",
  width: 1440,
  height: 1000,
  suffix: "?scale=3",
});
const restricted = await runCase({
  label: "restricted-base",
  width: 768,
  height: 1024,
  latency: 150,
  throughput: restrictedThroughputKib,
  blockImages: true,
});
const restrictedNarrow = await runCase({
  label: "restricted-narrow",
  width: 390,
  height: 844,
  latency: 150,
  throughput: restrictedThroughputKib,
  blockImages: true,
});

console.log(
  JSON.stringify(
    {
      station,
      stationTriple,
      recognizableGrowth:
        stationTriple.metrics.recognizableAt / station.metrics.recognizableAt,
      restricted,
      restrictedNarrow,
    },
    null,
    2,
  ),
);

await browser.close();
