import { chromium } from "playwright-core";

const chromePath = process.env.CHROME_PATH ?? "/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome";
const env = {
  ...process.env,
  HOME: "/home/liang",
  XDG_CACHE_HOME: "/home/liang/.cache",
  LD_LIBRARY_PATH: `/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu:${process.env.LD_LIBRARY_PATH ?? ""}`
};
const browser = await chromium.launch({
  headless: true, executablePath: chromePath, env,
  args: ["--no-sandbox", "--disable-dev-shm-usage", "--no-proxy-server"]
});
const context = await browser.newContext({ viewport: { width: 390, height: 844 }, locale: "zh-CN" });
const page = await context.newPage();
const errors = [];
page.on("pageerror", (error) => errors.push(error.message));
await page.goto("http://127.0.0.1:4188/?scenario=single", { waitUntil: "domcontentloaded" });
await page.waitForSelector('html[data-app-ready="true"]', { timeout: 10_000 });
await page.waitForFunction(() => document.documentElement.dataset.swRegistered === "true", { timeout: 5_000 }).catch(() => {});
await page.waitForTimeout(1_000);
await context.setOffline(true);
await page.reload({ waitUntil: "domcontentloaded", timeout: 15_000 });
await page.waitForSelector('html[data-app-ready="true"]', { timeout: 10_000 });
await page.waitForTimeout(500);
const result = await page.evaluate(() => ({
  ready: document.documentElement.dataset.appReady,
  connection: document.documentElement.dataset.connectionState,
  apiState: window.__SKI__.getState().state,
  trails: window.__SKI__.getState().store.trails.length,
  rows: document.querySelectorAll(".trail-row").length,
  bannerHidden: document.querySelector("#degraded-banner")?.hidden,
  bannerText: document.querySelector("#degraded-banner")?.innerText,
  lastSuccess: document.querySelector("#degraded-last-success")?.textContent,
  logs: window.__SKI__.getState().logs.map((log) => `${log.kind}:${log.message}`)
}));
console.log(JSON.stringify({ result, errors }, null, 2));
await context.setOffline(false).catch(() => {});
await context.close();
await browser.close();
if (result.apiState !== "degraded" || result.trails !== 1 || result.bannerHidden !== false || errors.length > 0) process.exit(1);
