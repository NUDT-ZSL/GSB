import { startArchiveServer } from "../src/server/archive-server.js";
import { launchChromium } from "../src/core/browser.js";
import { ensureDir, pathFromRoot } from "../src/util.js";
import { resolve } from "node:path";

ensureDir(pathFromRoot("artifacts"));
const server = await startArchiveServer();
const launched = await launchChromium();
try {
  const context = await launched.browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-CN" });
  const page = await context.newPage();
  context.on("request", (request) => console.log("REQ", request.method(), request.resourceType(), request.url()));
  context.on("requestfailed", (request) => console.log("REQFAIL", request.url(), request.failure()?.errorText));
  page.on("framenavigated", (frame) => console.log("NAV", frame === page.mainFrame(), frame.url()));
  page.on("console", (message) => console.log("CONSOLE", message.type(), message.text()));
  page.on("pageerror", (error) => console.log("PAGEERR", error.message));

  const direct = await page.goto(`${server.baseUrl}/catalog/sheets/GSB-NW-001`, { waitUntil: "load", timeout: 10_000 });
  console.log("DIRECT", direct?.status(), page.url(), await page.locator('[data-field="landing-sheet-no"]').textContent());

  const topicUrl = `${server.baseUrl}/?round=probe&scale=base&batch=BATCH-GSB-01`;
  await page.goto(topicUrl, { waitUntil: "networkidle", timeout: 20_000 });
  await page.waitForSelector('article[data-fragment-id="BATCH-GSB-01-F001"] a.map-link', { timeout: 10_000 });
  const selector = 'article[data-fragment-id="BATCH-GSB-01-F001"] a.map-link';
  console.log("ANCHOR", await page.locator(selector).evaluate((anchor) => anchor.outerHTML));
  try {
    await Promise.all([
      page.waitForNavigation({ waitUntil: "load", timeout: 10_000 }),
      page.locator(selector).click({ timeout: 10_000 }),
    ]);
    console.log("CLICK_OK", page.url());
    console.log("LANDING", await page.locator('[data-field="landing-sheet-no"]').textContent());
  } catch (error) {
    console.log("CLICK_ERROR", error instanceof Error ? error.stack : String(error));
    console.log("URL_AFTER_ERROR", page.url());
    await page.screenshot({ path: resolve(pathFromRoot("artifacts"), "probe-click-error.png"), fullPage: false });
  }
  await context.close();
} finally {
  await launched.browser.close();
  await server.close();
}
