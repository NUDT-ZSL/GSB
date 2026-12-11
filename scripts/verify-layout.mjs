import { chromium } from "playwright-core";

const executablePath =
  process.env.CHROMIUM_PATH ||
  "/home/liang/.cache/ms-playwright/chromium-1259/chrome-linux64/chrome";
const baseUrl = process.env.ARCHIVE_URL || "http://127.0.0.1:4173/";

const browser = await chromium.launch({ executablePath, headless: true });

async function inspect(width, height, suffix = "") {
  const page = await browser.newPage({
    viewport: { width, height },
    deviceScaleFactor: 1,
  });
  const errors = [];
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  page.on("pageerror", (error) => errors.push(error.message));

  await page.goto(`${baseUrl}${suffix}`, { waitUntil: "networkidle" });
  await page.waitForSelector(".sample-card");

  const result = await page.evaluate(() => {
    const cards = [...document.querySelectorAll(".sample-card")];
    const areas = [...document.querySelectorAll(".area-section")];
    const keys = new Set();
    let duplicateCount = 0;
    let overflowCount = 0;
    let clippedCount = 0;
    let missingMediaCount = 0;
    let badMediaCount = 0;
    const rows = new Map();

    for (const card of cards) {
      const code = card.querySelector(".sample-code")?.textContent?.trim() || "";
      const species = card.querySelector(".meta-item:nth-child(1) strong")?.textContent?.trim() || "";
      const age = card.querySelector(".meta-item:nth-child(2) strong")?.textContent?.trim() || "";
      const count = card.querySelector(".meta-item:nth-child(3) strong")?.textContent?.trim() || "";
      const description = card.querySelector(".sample-description")?.textContent?.trim() || "";
      const key = [code, species, age, count, description].join("\u001f");
      if (keys.has(key)) duplicateCount += 1;
      keys.add(key);

      const cardRect = card.getBoundingClientRect();
      const grid = card.closest(".card-grid");
      if (!grid) {
        overflowCount += 1;
        continue;
      }
      const gridRect = grid.getBoundingClientRect();
      if (cardRect.left < gridRect.left - 0.5 || cardRect.right > gridRect.right + 0.5) {
        overflowCount += 1;
      }

      const descriptionNode = card.querySelector(".sample-description");
      if (descriptionNode) {
        const style = getComputedStyle(descriptionNode);
        if (
          descriptionNode.scrollHeight > descriptionNode.clientHeight + 1 ||
          style.webkitLineClamp !== "none" ||
          style.maxHeight !== "none" ||
          style.overflowY === "hidden"
        ) {
          clippedCount += 1;
        }
      }

      const media = card.querySelector(".field-media");
      if (media) {
        const mediaRect = media.getBoundingClientRect();
        if (mediaRect.width <= 0 || mediaRect.height <= 0) badMediaCount += 1;
        if (media.classList.contains("is-missing")) missingMediaCount += 1;
        const rowKey = `${Math.round(cardRect.top)}:${Math.round(cardRect.left)}`;
        if (!rows.has(rowKey)) rows.set(rowKey, []);
        rows.get(rowKey).push(Math.round(mediaRect.top));
      }
    }

    const areaCounts = areas.map((area) => ({
      area: area.querySelector(".area-heading h3")?.textContent?.trim(),
      cards: area.querySelectorAll(".sample-card").length,
      number: area.querySelector(".area-number")?.textContent?.trim(),
    }));

    const missingStarts = [...document.querySelectorAll(".field-media.is-missing")].map(
      (media) => Math.round(media.getBoundingClientRect().top),
    );

    return {
      cards: cards.length,
      areas: areas.length,
      areaCounts,
      duplicateCount,
      overflowCount,
      clippedCount,
      missingMediaCount,
      missingStarts: missingStarts.slice(0, 12),
      badMediaCount,
      documentHeight: document.documentElement.scrollHeight,
      dataCount: document.querySelector(".archive")?.getAttribute("data-card-count"),
      ready: document.documentElement.dataset.archiveReady,
      firstCard: cards[0]?.querySelector(".sample-description")?.textContent?.length,
    };
  });

  return { page, errors, result };
}

const checks = [];
for (const [width, height] of [
  [390, 844],
  [768, 1024],
  [1440, 1000],
]) {
  const { page, errors, result } = await inspect(width, height);
  checks.push({ width, ...result, errors });
  await page.screenshot({
    path: `artifacts/screens/check-${width}.png`,
    fullPage: false,
  });

  if (width === 1440) {
    const card = page.locator(".sample-card").first();
    await card.click();
    const open = await page.locator(".sample-card").first().evaluate((node) => ({
      open: node.classList.contains("is-open"),
      extraHidden: node.querySelector(".card-extra")?.hidden,
      extraText: node.querySelector(".card-extra")?.textContent?.trim().length,
    }));
    checks.at(-1).open = open;
    await page.screenshot({
      path: "artifacts/screens/check-1440-open.png",
      fullPage: false,
    });
  }

  await page.close();
}

const resizePage = await browser.newPage({ viewport: { width: 390, height: 844 } });
await resizePage.goto(baseUrl, { waitUntil: "networkidle" });
const narrowLayout = await resizePage.evaluate(() =>
  [...document.querySelectorAll(".sample-card")].slice(0, 30).map((card) => {
    const rect = card.getBoundingClientRect();
    return {
      code: card.getAttribute("data-sample-code"),
      width: Math.round(rect.width),
      top: Math.round(rect.top + scrollY),
      left: Math.round(rect.left),
    };
  }),
);
await resizePage.setViewportSize({ width: 1440, height: 1000 });
await resizePage.waitForTimeout(50);
const wideLayout = await resizePage.evaluate(() =>
  [...document.querySelectorAll(".sample-card")].slice(0, 30).map((card) => {
    const rect = card.getBoundingClientRect();
    return {
      code: card.getAttribute("data-sample-code"),
      width: Math.round(rect.width),
      top: Math.round(rect.top + scrollY),
      left: Math.round(rect.left),
    };
  }),
);
await resizePage.setViewportSize({ width: 390, height: 844 });
await resizePage.waitForTimeout(50);
const narrowAgain = await resizePage.evaluate(() =>
  [...document.querySelectorAll(".sample-card")].slice(0, 30).map((card) => {
    const rect = card.getBoundingClientRect();
    return {
      code: card.getAttribute("data-sample-code"),
      width: Math.round(rect.width),
      top: Math.round(rect.top + scrollY),
      left: Math.round(rect.left),
    };
  }),
);
const resizeClickLatency = await resizePage.evaluate(async () => {
  const card = document.querySelector(".sample-card");
  if (!card) return null;
  const start = performance.now();
  card.click();
  await new Promise((resolve) => requestAnimationFrame(resolve));
  return performance.now() - start;
});

const triple = await inspect(1440, 1000, "?scale=3");
checks.push({ width: "1440-triple", ...triple.result, errors: triple.errors });
await triple.page.screenshot({
  path: "artifacts/screens/check-triple.png",
  fullPage: false,
});

console.log(
  JSON.stringify(
    {
      checks,
      resize: {
        narrowWidth: narrowLayout[0]?.width,
        wideWidth: wideLayout[0]?.width,
        narrowAgainWidth: narrowAgain[0]?.width,
        sameAfterRoundTrip: JSON.stringify(narrowLayout) === JSON.stringify(narrowAgain),
        wideTopSpread: new Set(wideLayout.map((item) => item.top)).size,
        resizeClickLatency,
      },
    },
    null,
    2,
  ),
);

await resizePage.close();
await triple.page.close();
await browser.close();
