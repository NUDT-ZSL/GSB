// 快速冒烟：构建产物 + 真实 Chromium 下验证首屏可读、手势浏览、内容与失败标识。
// 用法：node scripts/smoke.mjs [base|triple] [tablet|desk]
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { get as httpGet } from "node:http";
import {
  VIEWPORTS,
  LINKS,
  startServer,
  launchBrowser,
  waitForAppReady,
  attachRequestLog,
  categoryOf,
  sleep,
  projectRoot
} from "./acceptance-lib.mjs";

const scale = process.argv[2] ?? process.env.SCALE ?? "base";
const viewName = process.argv[3] ?? process.env.VIEWPORT ?? "tablet";
const viewport = VIEWPORTS[viewName] ?? VIEWPORTS.tablet;

const smokePort = Number(process.env.SMOKE_PORT ?? process.env.ACCEPT_PORT ?? process.env.PORT ?? 46120);
const baseUrl = `http://127.0.0.1:${smokePort}`;

function checkHealthy(port) {
  return new Promise((resolve) => {
    const request = httpGet({ host: "127.0.0.1", port, path: "/__health", timeout: 800 }, (response) => {
      response.resume();
      response.on("end", () => resolve(response.statusCode === 200));
    });
    request.on("error", () => resolve(false));
    request.on("timeout", () => {
      request.destroy();
      resolve(false);
    });
  });
}

// 兼容两种用法：平台脚本可能已在外部启动 node scripts/server.mjs；
// 若端口已有健康服务则复用，否则由冒烟脚本自行拉起静态服务。
const external = await checkHealthy(smokePort);
const server = external
  ? { url: baseUrl, stop() {} }
  : await startServer(smokePort);
if (!external) {
  process.on("exit", () => {
    try {
      server.stop();
    } catch {
      // 退出清理。
    }
  });
}
const browser = await launchBrowser();
const context = await browser.newContext({ viewport: { width: viewport.width, height: viewport.height }, locale: "zh-CN" });
const page = await context.newPage();
const pageErrors = [];
page.on("pageerror", (error) => pageErrors.push(error.stack ?? error.message));
const requests = attachRequestLog(page);

const cdp = await context.newCDPSession(page);
await cdp.send("Network.enable");
await cdp.send("Network.emulateNetworkConditions", {
  offline: false,
  latency: LINKS.normal.latencyMs,
  downloadThroughput: LINKS.normal.downloadBytesPerSecond,
  uploadThroughput: LINKS.normal.uploadBytesPerSecond
});

const navStart = Date.now();
await page.goto(`${server.url}/?dataset=${scale}`, { waitUntil: "domcontentloaded", timeout: 20_000 });
await waitForAppReady(page);
const readyInfo = await page.evaluate(() => ({
  readyAt: Number(document.documentElement.dataset.firstRenderAt),
  apiReady: Boolean(window.__GARDEN__),
  counts: (() => {
    const m = window.__GARDEN__.getManifest();
    return { zones: m.zones.length, nursery: m.nurseryList.length, firstZone: m.firstScreenZoneId };
  })(),
  nurseryRows: document.querySelectorAll("[data-list-item-id]").length,
  zoneRows: document.querySelectorAll("[data-zone-row]").length,
  overlayNotes: document.querySelectorAll("[data-annotation-id]").length,
  budget: window.__GARDEN__.getAudit().firstScreenBudget ? null : null
}));
const wallMs = Date.now() - navStart;

// 真实手势：依次把前 3 个分区拖到画布中心并缩放。
const tour = [];
const zones = await page.evaluate(() => window.__GARDEN__.getManifest().zones.map((z) => ({ id: z.id, center: z.center, bbox: z.bbox })));
for (const zone of zones.slice(0, 3)) {
  const rect = await page.evaluate(() => window.__GARDEN__.getStageRect());
  const screen = await page.evaluate((point) => window.__GARDEN__.projectWorldToScreen(point.x, point.y), zone.center);
  const cx = rect.left + rect.width / 2;
  const cy = rect.top + rect.height / 2;
  await page.mouse.move(cx, cy);
  await page.mouse.wheel(0, -240);
  await sleep(60);
  const target = await page.evaluate(({ z, r }) => {
    const s = window.__GARDEN__.projectWorldToScreen(z.center.x, z.center.y);
    return { dx: r.left + r.width / 2 - s.x, dy: r.top + r.height / 2 - s.y };
  }, { z: zone, r: rect });
  await page.mouse.move(cx, cy);
  await page.mouse.down();
  const steps = 6;
  for (let i = 1; i <= steps; i += 1) {
    await page.mouse.move(cx + (target.dx * i) / steps, cy + (target.dy * i) / steps, { steps: 1 });
    await sleep(8);
  }
  await page.mouse.up();
  const t0 = Date.now();
  await page.evaluate((id) => window.__GARDEN__.whenZoneSettled(id), zone.id);
  tour.push({ zone: zone.id, latencyMs: Date.now() - t0 });
}

const detail = await page.evaluate(async (id) => {
  await window.__GARDEN__.selectZone(id);
  const snap = window.__GARDEN__.getDetailSnapshot(id);
  return { annotations: snap.annotations.length, components: snap.components.length, firstText: snap.annotations[0]?.text.slice(0, 40), longText: snap.annotations.some((n) => n.text.length >= 120) };
}, zones[3]?.id ?? zones[0].id);

const audit = await page.evaluate(() => window.__GARDEN__.getAudit());
const cls = await page.evaluate(() => window.__GARDEN__.getCls());
const budget = audit;
const budgetResources = budget.records.filter((r) => ["script", "style", "icon", "font"].includes(r.category));
const budgetBytes = budgetResources.reduce((sum, r) => sum + r.bytes, 0);
const iconFont = budgetResources.filter((r) => r.category === "icon" || r.category === "font").length;

mkdirSync(join(projectRoot, "reports", "screenshots"), { recursive: true });
const shotPath = join(projectRoot, "reports", "screenshots", `smoke-${scale}-${viewName}.png`);
await page.screenshot({ path: shotPath });

const iconRequests = requests.filter((r) => categoryOf(r.url) === "icon" || categoryOf(r.url) === "font");
const iconUrls = iconRequests.map((r) => r.url.split("?")[0]);
const duplicateIcons = iconUrls.filter((url, index) => iconUrls.indexOf(url) !== index);

const result = {
  scale, viewport: viewName, wallMs, readyAtPerfMs: readyInfo.readyAt,
  counts: readyInfo.counts, nurseryRowsDom: readyInfo.nurseryRows, zoneRowsDom: readyInfo.zoneRows,
  initialOverlayNotes: readyInfo.overlayNotes, tour, detail, cls,
  budget: { requests: budgetResources.length, bytesKiB: Math.round(budgetBytes / 1024 * 10) / 10, iconFontRequests: iconFont },
  duplicateIconUrls: [...new Set(duplicateIcons)],
  requestCount: requests.length,
  failedRequests: requests.filter((r) => r.status === 0 || (r.status && r.status >= 400)).map((r) => ({ url: r.url.split("?")[0], status: r.status, failed: r.failed })),
  pageErrors,
  screenshot: shotPath
};
writeFileSync(join(projectRoot, "reports", "smoke-result.json"), JSON.stringify(result, null, 2));
console.log(JSON.stringify(result, null, 2));

await context.close();
await browser.close();
server.stop();
const ok = pageErrors.length === 0 && readyInfo.nurseryRows === readyInfo.counts.nursery && readyInfo.zoneRows === readyInfo.counts.zones && result.budget.requests <= 24 && result.budget.bytesKiB <= 400 && duplicateIcons.length === 0;
console.log(ok ? "SMOKE_OK" : "SMOKE_FAIL");
process.exit(ok ? 0 : 1);
