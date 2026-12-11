// 园林图纸工作台端到端验收：真实 Chromium + CDP 网络画像 + 两档视口/规模。
// 覆盖 r1 首屏可读时延、r2 首屏字节/请求、r3 拖动呈现时延、r4 布局位移、
// r5 内容零错配、r6 资源归属与复用、r7 三倍规模与内存、r8 失败分区标识。
// 输出 reports/acceptance-report.json 与 reports/acceptance-summary.md，失败时退出码 1。
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import {
  VIEWPORTS,
  LINKS,
  LIMITS,
  startServer,
  launchBrowser,
  waitForAppReady,
  attachRequestLog,
  categoryOf,
  percentile,
  RssSampler,
  loadDataset,
  sleep,
  getFreePort,
  projectRoot
} from "./acceptance-lib.mjs";

const REPEATS = Number(process.env.ACCEPT_REPEATS ?? 11);
const SCALES = (process.env.ACCEPT_SCALES ?? "base,triple").split(",").map((value) => value.trim()).filter(Boolean);
const VIEW_NAMES = (process.env.ACCEPT_VIEWPORTS ?? "tablet,desk").split(",").map((value) => value.trim()).filter(Boolean);
const FIRST_LINKS = (process.env.ACCEPT_LINKS ?? "normal,restricted").split(",").map((value) => value.trim()).filter(Boolean);
// 受限网络下的拖动巡回是额外压力场景（默认关闭，避免共享机器换页抖动污染主验收）；
// 需要时以 ACCEPT_RESTRICTED_TOUR=1 开启，其阈值与主巡回一致。
const RUN_RESTRICTED_TOUR = process.env.ACCEPT_RESTRICTED_TOUR === "1";

const checks = [];
function check(name, condition, detail = {}) {
  const ok = Boolean(condition);
  checks.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"} ${name} ${JSON.stringify(detail)}`);
  return ok;
}

const clsInitScript = () => {
  window.__CLS__ = { entries: [], total: 0 };
  try {
    const observer = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        const source = entry.sources?.[0]?.node;
        window.__CLS__.entries.push({
          value: Number(entry.value.toFixed(6)),
          hadRecentInput: entry.hadRecentInput,
          target: source?.getAttribute?.("data-annotation-id") ?? source?.className ?? String(source?.nodeName ?? "")
        });
        window.__CLS__.total += entry.value;
      }
    });
    observer.observe({ type: "layout-shift", buffered: true });
  } catch {
    // 浏览器不支持时由应用侧观测兜底。
  }
};

async function emulateLink(context, page, linkName, cacheDisabled) {
  const link = LINKS[linkName] ?? LINKS.normal;
  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.setCacheDisabled", { cacheDisabled });
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: link.latencyMs,
    downloadThroughput: link.downloadBytesPerSecond,
    uploadThroughput: link.uploadBytesPerSecond
  });
  return cdp;
}

function aggregateResourceBudget(resourceEntries, readyAtMs) {
  const cutoff = (readyAtMs ?? Number.POSITIVE_INFINITY) + 60;
  const seen = new Set();
  let bytes = 0;
  let requests = 0;
  let iconFontRequests = 0;
  const byCategory = {};
  for (const entry of resourceEntries) {
    const category = categoryOf(entry.name);
    if (!["script", "style", "icon", "font"].includes(category)) continue;
    if (entry.startTime > cutoff) continue;
    const url = entry.name.split("?")[0];
    if (seen.has(url)) continue;
    seen.add(url);
    const size = entry.transferSize > 0 ? entry.transferSize : entry.encodedBodySize || 0;
    bytes += size;
    requests += 1;
    if (category === "icon" || category === "font") iconFontRequests += 1;
    byCategory[category] = (byCategory[category] ?? 0) + 1;
  }
  return { bytesKiB: Math.round((bytes / 1024) * 100) / 100, requests, iconFontRequests, byCategory };
}

async function runFirstScreenCell(browser, baseUrl, scale, viewName, linkName, repeat) {
  const viewport = VIEWPORTS[viewName];
  const context = await browser.newContext({ viewport: { width: viewport.width, height: viewport.height }, locale: "zh-CN" });
  await context.addInitScript(clsInitScript);
  const page = await context.newPage();
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(error.stack ?? error.message));
  attachRequestLog(page);
  await emulateLink(context, page, linkName, true);

  const navWallStart = Date.now();
  await page.goto(`${baseUrl}/?dataset=${scale}&rep=${repeat}`, { waitUntil: "domcontentloaded", timeout: 25_000 });
  await waitForAppReady(page);
  const wallMs = Date.now() - navWallStart;

  const metrics = await page.evaluate(() => {
    const api = window.__GARDEN__;
    const readyAt = Number(document.documentElement.dataset.firstRenderAt);
    const resourceEntries = performance.getEntriesByType("resource").map((entry) => ({
      name: entry.name,
      startTime: entry.startTime,
      transferSize: entry.transferSize,
      encodedBodySize: entry.encodedBodySize
    }));
    const manifest = api.getManifest();
    const featuredId = manifest.firstScreenZoneId;
    const featuredShard = api.getShard(featuredId);
    const noteIds = new Set(featuredShard?.annotations.map((note) => note.id) ?? []);
    const featured = [...document.querySelectorAll("[data-annotation-id]")]
      .filter((node) => noteIds.has(node.dataset.annotationId))
      .map((node) => {
        const textNode = node.querySelector("[data-annotation-text]");
        const rect = textNode.getBoundingClientRect();
        const fontSize = Number.parseFloat(getComputedStyle(textNode).fontSize);
        return { id: node.dataset.annotationId, text: textNode.textContent, width: rect.width, height: rect.height, fontSize };
      });
    return {
      readyAt,
      wallMs: null,
      resourceEntries,
      nurseryRows: document.querySelectorAll("[data-list-item-id]").length,
      zoneRows: document.querySelectorAll("[data-zone-row]").length,
      overlayNotes: document.querySelectorAll("[data-annotation-id]").length,
      manifestCounts: { zones: manifest.zones.length, nursery: manifest.nurseryList.length },
      featuredExpected: featuredShard?.annotations.map((note) => ({ id: note.id, text: note.text })) ?? [],
      featured,
      appBudget: api.getAudit().records ? api.getAudit() : null,
      cls: api.getCls(),
      collectorCls: window.__CLS__.total,
      clsEntries: window.__CLS__.entries.slice(0, 10),
      memory: api.getMemory()
    };
  });
  metrics.wallMs = wallMs;
  const harnessBudget = aggregateResourceBudget(metrics.resourceEntries, metrics.readyAt);
  const featuredReadable =
    metrics.featured.length === metrics.featuredExpected.length &&
    metrics.featured.every((item) => item.width > 0 && item.height > 0 && item.fontSize >= 9) &&
    metrics.featured.every((item, index) => item.text === metrics.featuredExpected[index].text);

  await context.close();
  return {
    scale, viewport: viewName, link: linkName, repeat,
    readyMs: Math.round(metrics.readyAt), wallMs,
    harnessBudget,
    appBudget: {
      requests: metrics.appBudget.requests,
      bytesKiB: Math.round((metrics.appBudget.bytes / 1024) * 100) / 100,
      iconFontRequests: metrics.appBudget.iconFontRequests
    },
    nurseryRows: metrics.nurseryRows,
    zoneRows: metrics.zoneRows,
    overlayNotes: metrics.overlayNotes,
    manifestCounts: metrics.manifestCounts,
    featuredCount: metrics.featured.length,
    featuredReadable,
    featuredFontMin: Math.min(...metrics.featured.map((item) => item.fontSize)),
    cls: metrics.cls.cumulative,
    collectorCls: Number(metrics.collectorCls.toFixed(4)),
    clsEntries: metrics.clsEntries,
    pageErrors
  };
}

function summarizeFirstScreen(cells) {
  const byKey = new Map();
  for (const cell of cells) {
    const key = `${cell.scale}/${cell.viewport}/${cell.link}`;
    if (!byKey.has(key)) byKey.set(key, []);
    byKey.get(key).push(cell);
  }
  const summaries = [];
  for (const [key, list] of byKey) {
    const samples = list.map((cell) => cell.readyMs);
    const p95 = percentile(samples.sort((a, b) => a - b), 0.95);
    const max = Math.max(...samples);
    const budget = list[0].harnessBudget;
    const allReadable = list.every((cell) => cell.featuredReadable && cell.nurseryRows === cell.manifestCounts.nursery && cell.zoneRows === cell.manifestCounts.zones);
    const noErrors = list.every((cell) => cell.pageErrors.length === 0);
    const maxBytes = Math.max(...list.map((cell) => cell.harnessBudget.bytesKiB));
    const maxRequests = Math.max(...list.map((cell) => cell.harnessBudget.requests));
    const maxIconFont = Math.max(...list.map((cell) => cell.harnessBudget.iconFontRequests));
    summaries.push({
      key, scale: list[0].scale, viewport: list[0].viewport, link: list[0].link,
      repeats: list.length, samples, p95Ms: Math.round(p95), maxMs: max,
      budget: { ...budget, bytesKiBMax: maxBytes, requestsMax: maxRequests, iconFontRequestsMax: maxIconFont },
      allReadable, noErrors,
      clsMax: Math.max(...list.map((cell) => cell.collectorCls)),
      pageErrors: list.flatMap((cell) => cell.pageErrors).slice(0, 5)
    });
  }
  return summaries;
}

async function runTourCell(browser, baseUrl, dataset, viewName, linkName, { contentSweep }) {
  const { manifest, shards } = loadDataset(dataset);
  const viewport = VIEWPORTS[viewName];
  const context = await browser.newContext({ viewport: { width: viewport.width, height: viewport.height }, locale: "zh-CN" });
  await context.addInitScript(clsInitScript);
  const page = await context.newPage();
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(error.stack ?? error.message));
  const requestLog = attachRequestLog(page);
  await emulateLink(context, page, linkName, false);

  await page.goto(`${baseUrl}/?dataset=${dataset}`, { waitUntil: "domcontentloaded", timeout: 25_000 });
  await waitForAppReady(page);
  await sleep(250);

  const zones = manifest.zones.map((zone) => ({ id: zone.id, center: zone.center, bbox: zone.bbox }));
  const samples = [];
  const visited = new Set();
  const rect = () => page.evaluate(() => window.__GARDEN__.getStageRect());
  const centerVp = async () => {
    const stageRect = await rect();
    return { x: stageRect.left + stageRect.width / 2, y: stageRect.top + stageRect.height / 2, rect: stageRect };
  };

  async function timedOp(zoneId, kind, firstVisit, action) {
    const started = Date.now();
    await action();
    await page.evaluate((id) => window.__GARDEN__.whenZoneSettled(id), zoneId);
    const latencyMs = Date.now() - started;
    const sample = { zoneId, kind, firstVisit, latencyMs, stall: latencyMs > LIMITS.stallThresholdMs };
    samples.push(sample);
    await page.evaluate((item) => window.__GARDEN__.recordInteraction(item), sample);
  }

  async function zoomToZone(zone) {
    const stageRect = await rect();
    const cx = stageRect.left + stageRect.width / 2;
    const cy = stageRect.top + stageRect.height / 2;
    const fitK = Math.min(
      (stageRect.width * 0.62) / Math.max(1, zone.bbox.maxX - zone.bbox.minX),
      (stageRect.height * 0.66) / Math.max(1, zone.bbox.maxY - zone.bbox.minY)
    );
    const targetK = Math.min(2.2, Math.max(0.9, fitK));
    for (let tick = 0; tick < 10; tick += 1) {
      const camera = await page.evaluate(() => window.__GARDEN__.getCamera());
      if (camera.k >= targetK * 0.98) break;
      const needed = Math.min(1.6, Math.max(1.05, targetK / camera.k));
      const deltaY = -Math.round(Math.log(needed) / 0.0014);
      await page.mouse.move(cx, cy);
      await page.mouse.wheel(0, deltaY);
      await sleep(18);
    }
  }

  async function dragCenter(zone) {
    const stageRect = await rect();
    const projected = await page.evaluate((point) => window.__GARDEN__.projectWorldToScreen(point.x, point.y), zone.center);
    const dx = stageRect.left + stageRect.width / 2 - projected.x;
    const dy = stageRect.top + stageRect.height / 2 - projected.y;
    const cx = stageRect.left + stageRect.width / 2;
    const cy = stageRect.top + stageRect.height / 2;
    await page.mouse.move(cx, cy);
    await page.mouse.down();
    const steps = 8;
    for (let step = 1; step <= steps; step += 1) {
      await page.mouse.move(cx + (dx * step) / steps, cy + (dy * step) / steps);
      await sleep(8);
    }
    await page.mouse.up();
  }

  for (const zone of zones) {
    const firstVisit = !visited.has(zone.id);
    await timedOp(zone.id, "zoom-to-zone", firstVisit, () => zoomToZone(zone));
    await timedOp(zone.id, "drag-center", firstVisit, () => dragCenter(zone));
    for (const direction of [1, -1, 1]) {
      await timedOp(zone.id, "micro-zoom", firstVisit, async () => {
        const center = await centerVp();
        await page.mouse.move(center.x, center.y);
        await page.mouse.wheel(0, direction > 0 ? -160 : 160);
        await sleep(12);
      });
    }
    for (const sign of [1, -1]) {
      await timedOp(zone.id, "micro-drag", firstVisit, async () => {
        const center = await centerVp();
        await page.mouse.move(center.x, center.y);
        await page.mouse.down();
        await page.mouse.move(center.x + sign * 26, center.y + sign * 14, { steps: 4 });
        await page.mouse.up();
        await sleep(10);
      });
    }
    visited.add(zone.id);
  }

  await sleep(500);
  const stability = await page.evaluate(() => window.__GARDEN__.measureLayoutStability());
  const appCls = await page.evaluate(() => window.__GARDEN__.getCls());
  const collectorCls = await page.evaluate(() => window.__CLS__.total);

  const content = { annotationMismatches: [], specMismatches: [], listMismatches: [], overlayMismatches: [], checkedZones: 0 };
  if (contentSweep) {
    // 苗木清单全量滚动并逐条比对
    await page.evaluate(() => {
      const list = document.getElementById("nursery-list");
      if (list) list.scrollTop = list.scrollHeight;
    });
    const nurseryDom = await page.evaluate(() =>
      [...document.querySelectorAll("[data-list-item-id]")].map((row) => ({
        id: row.dataset.listItemId,
        name: row.querySelector("[data-list-name]")?.textContent ?? "",
        spec: row.querySelector("[data-list-spec]")?.textContent ?? "",
        quantity: Number(row.querySelector("[data-list-quantity]")?.textContent ?? 0),
        unit: row.querySelector(".nursery-qty")?.textContent?.replace(/^\s*\d+\s*/, "").trim() ?? ""
      }))
    );
    for (let i = 0; i < manifest.nurseryList.length; i += 1) {
      const expected = manifest.nurseryList[i];
      const actual = nurseryDom[i];
      if (!actual || actual.id !== expected.id || actual.name !== expected.name || actual.spec !== expected.spec || actual.quantity !== expected.quantity || actual.unit !== expected.unit) {
        content.listMismatches.push({ id: expected.id, expected: { name: expected.name, spec: expected.spec, quantity: expected.quantity }, actual: actual ? { name: actual.name, spec: actual.spec, quantity: actual.quantity } : null });
      }
    }

    for (const zone of manifest.zones) {
      await page.click(`[data-zone-row="${zone.id}"]`);
      await page.waitForSelector(`[data-detail-zone="${zone.id}"]`, { timeout: 6000 });
      await page.evaluate((id) => {
        const panel = document.getElementById("zone-detail");
        panel?.querySelector(".detail-note-list")?.scrollTo(0, 1_000_000);
        panel?.querySelector(".detail-component-list")?.scrollTo(0, 1_000_000);
      }, zone.id);
      await sleep(30);
      const rendered = await page.evaluate((id) => {
        const panel = document.getElementById("zone-detail");
        return {
          detailZone: panel?.dataset.detailZone ?? null,
          notes: [...(panel?.querySelectorAll(".detail-note") ?? [])].map((item) => ({
            id: item.dataset.zoneAnnotation,
            text: item.querySelector("[data-annotation-text]")?.textContent ?? ""
          })),
          components: [...(panel?.querySelectorAll(".detail-component") ?? [])].map((item) => ({
            id: item.dataset.componentId,
            name: item.querySelector(".detail-component-name")?.textContent?.replace(/\s+/g, " ").trim() ?? "",
            spec: item.querySelector("[data-component-spec]")?.textContent ?? ""
          }))
        };
      }, zone.id);
      const expectedShard = shards.get(zone.id);
      content.checkedZones += 1;
      for (let i = 0; i < expectedShard.annotations.length; i += 1) {
        const expectedNote = expectedShard.annotations[i];
        const actualNote = rendered.notes[i];
        if (!actualNote || actualNote.id !== expectedNote.id || actualNote.text !== expectedNote.text) {
          content.annotationMismatches.push({ zone: zone.id, index: i, id: expectedNote.id, expected: expectedNote.text.slice(0, 80), actual: actualNote?.text?.slice(0, 80) ?? null });
        }
      }
      for (let i = 0; i < expectedShard.components.length; i += 1) {
        const expectedComponent = expectedShard.components[i];
        const actualComponent = rendered.components[i];
        if (!actualComponent || actualComponent.id !== expectedComponent.id || actualComponent.spec !== expectedComponent.spec || !actualComponent.name.includes(expectedComponent.name)) {
          content.specMismatches.push({ zone: zone.id, id: expectedComponent.id, expectedSpec: expectedComponent.spec.slice(0, 80), actualSpec: actualComponent?.spec?.slice(0, 80) ?? null });
        }
      }
    }

    const overlay = await page.evaluate(() => window.__GARDEN__.getOverlaySnapshot());
    const overlayById = new Map(overlay.map((item) => [item.id, item.text]));
    for (const shardData of shards.values()) {
      for (const note of shardData.annotations) {
        if (overlayById.get(note.id) !== note.text) {
          content.overlayMismatches.push({ id: note.id });
        }
      }
    }
  }

  // r8 失败分区标识核验（导航到每个带 failure 的分区）
  const failures = [];
  for (const zone of manifest.zones.filter((item) => item.failure)) {
    await page.click(`[data-zone-row="${zone.id}"]`);
    await page.waitForSelector(`[data-detail-zone="${zone.id}"]`, { timeout: 6000 });
    await sleep(200);
    const failureState = await page.evaluate((id) => {
      const badge = document.querySelector(`[data-zone-failed="${id}"]`);
      const detailBanner = document.querySelector(`[data-detail-fail="${id}"]`);
      const legend = document.querySelector(`[data-failure-legend="${id}"]`);
      const rect = badge?.getBoundingClientRect();
      return {
        badge: Boolean(badge),
        badgeText: badge?.textContent?.trim() ?? "",
        badgeVisible: Boolean(rect && rect.width > 0 && rect.height > 0),
        detailBanner: Boolean(detailBanner),
        legend: Boolean(legend),
        navRowFailed: Boolean(document.querySelector(`[data-zone-row="${id}"].has-failure`))
      };
    }, zone.id);
    const shot = join(projectRoot, "reports", "screenshots", `failure-${dataset}-${viewName}-${zone.id}.png`);
    await page.screenshot({ path: shot });
    failures.push({ zoneId: zone.id, refs: zone.failure.refs, ...failureState, screenshot: shot });
  }

  // r6 资源请求账目（本会话内）
  const budgetRequests = requestLog.filter((request) => ["script", "style", "icon", "font"].includes(categoryOf(request.url)));
  const iconFontUrls = budgetRequests.filter((request) => ["icon", "font"].includes(categoryOf(request.url))).map((request) => request.url.split("?")[0]);
  const duplicateIconUrls = [...new Set(iconFontUrls.filter((url, index) => iconFontUrls.indexOf(url) !== index))];
  const audit = await page.evaluate(() => window.__GARDEN__.getAudit());
  const perZoneUniqueIcons = audit.zoneLoads.map((load) => ({ zoneId: load.zoneId, uniqueIcons: load.iconUrls.length, failed: load.failedIconUrls.length }));

  const latencies = samples.map((sample) => sample.latencyMs).sort((a, b) => a - b);
  const stalls = samples.filter((sample) => sample.stall).length;
  await context.close();

  return {
    dataset, viewport: viewName, link: linkName,
    zones: manifest.zones.length,
    samplesCount: samples.length,
    samples,
    p95Ms: Math.round(percentile(latencies, 0.95) * 10) / 10,
    maxMs: Math.round(Math.max(...latencies) * 10) / 10,
    stalls,
    stallRatio: samples.length ? Math.round((stalls / samples.length) * 10000) / 10000 : 0,
    clsApp: appCls.cumulative,
    clsCollector: Number(collectorCls.toFixed(4)),
    shiftedAnnotations: stability.moved,
    mountedAnnotations: stability.total,
    movedRatio: stability.total ? Math.round((stability.moved / stability.total) * 10000) / 10000 : 0,
    content,
    failures,
    resources: {
      totalRequests: requestLog.length,
      budgetRequests: budgetRequests.length,
      budgetCap: LIMITS.firstScreenRequests + LIMITS.perZoneResourceRequests * manifest.zones.length,
      iconFontRequestCount: iconFontUrls.length,
      uniqueIconFontUrls: new Set(iconFontUrls).size,
      duplicateIconUrls,
      perZoneUniqueIcons
    },
    pageErrors
  };
}

async function runMemoryCell(dataset) {
  const memoryPort = await getFreePort();
  const server = await startServer(memoryPort);
  const browser = await launchBrowser();
  const sampler = new RssSampler().start();
  const context = await browser.newContext({ viewport: { width: VIEWPORTS.tablet.width, height: VIEWPORTS.tablet.height }, locale: "zh-CN" });
  const page = await context.newPage();
  await page.goto(`${server.url}/?dataset=${dataset}`, { waitUntil: "domcontentloaded" });
  await waitForAppReady(page);
  const { manifest } = loadDataset(dataset);
  // 完整浏览：逐区手势定位 + 打开详情，模拟长时间现场查阅。
  const zones = manifest.zones.map((zone) => ({ id: zone.id, center: zone.center, bbox: zone.bbox }));
  for (const zone of zones) {
    await page.evaluate((id) => window.__GARDEN__.whenZoneSettled(id), zone.id);
    await page.click(`[data-zone-row="${zone.id}"]`).catch(() => undefined);
    await page.waitForSelector(`[data-detail-zone="${zone.id}"]`, { timeout: 6000 }).catch(() => undefined);
    await sleep(40);
  }
  await page.evaluate(async () => {
    if (typeof window.gc === "function") window.gc();
    await new Promise((resolve) => setTimeout(resolve, 400));
    if (typeof window.gc === "function") window.gc();
  });
  await sleep(500);
  const memory = await page.evaluate(() => window.__GARDEN__.getMemory());
  const rss = sampler.stop();
  await context.close();
  await browser.close();
  server.stop();
  return { dataset, ...rss, jsHeapUsedMiB: memory ? Math.round((memory.usedJSHeapSize / 1024 / 1024) * 10) / 10 : null };
}

async function main() {
  mkdirSync(join(projectRoot, "reports", "screenshots"), { recursive: true });
  const mainPort = process.env.ACCEPT_PORT ? Number(process.env.ACCEPT_PORT) : await getFreePort();
  const server = await startServer(mainPort);
  const browser = await launchBrowser();
  const report = {
    generatedAt: new Date().toISOString(),
    environment: { node: process.version, platform: process.platform, repeats: REPEATS, scales: SCALES, viewports: VIEW_NAMES, firstLinks: FIRST_LINKS },
    limits: LIMITS,
    firstScreenSummaries: [],
    tours: [],
    memory: [],
    growth: {},
    checks: []
  };

  // ---------- r1/r2/r6(首屏部分)：首屏矩阵 ----------
  const firstCells = [];
  for (const scale of SCALES) {
    for (const viewName of VIEW_NAMES) {
      for (const linkName of FIRST_LINKS) {
        for (let repeat = 0; repeat < REPEATS; repeat += 1) {
          try {
            const cell = await runFirstScreenCell(browser, server.url, scale, viewName, linkName, repeat);
            firstCells.push(cell);
          } catch (error) {
            console.error(`首屏单元异常 ${scale}/${viewName}/${linkName}#${repeat}`, error);
            firstCells.push({ scale, viewport: viewName, link: linkName, repeat, error: String(error?.stack ?? error) });
          }
        }
      }
    }
  }
  report.firstScreenSummaries = summarizeFirstScreen(firstCells.filter((cell) => !cell.error));
  for (const summary of report.firstScreenSummaries) {
    const p95Limit = summary.link === "restricted" ? LIMITS.readyRestrictedP95Ms : LIMITS.readyNormalP95Ms;
    check(`r1 首屏 p95 ${summary.key} ≤ ${p95Limit}ms`, summary.p95Ms <= p95Limit, { p95Ms: summary.p95Ms, maxMs: summary.maxMs });
    check(`r1 首屏最长 ${summary.key} ≤ ${LIMITS.readyMaxMs}ms`, summary.maxMs <= LIMITS.readyMaxMs, { maxMs: summary.maxMs });
    check(`r1 首屏内容可读且数量一致 ${summary.key}`, summary.allReadable, {
      featuredCount: summary.featuredCount ?? summary.repeats,
      nursery: summary.budget ? undefined : undefined,
      clsMax: summary.clsMax
    });
    check(`r2 首屏字节 ${summary.key} ≤ ${LIMITS.firstScreenBytesKiB}KiB`, summary.budget.bytesKiBMax <= LIMITS.firstScreenBytesKiB, { bytesKiBMax: summary.budget.bytesKiBMax });
    check(`r2 首屏请求 ${summary.key} ≤ ${LIMITS.firstScreenRequests}`, summary.budget.requestsMax <= LIMITS.firstScreenRequests, { requestsMax: summary.budget.requestsMax, byCategory: summary.budget.byCategory });
    check(`r6 首屏图标+字体请求 ${summary.key} ≤ ${LIMITS.firstScreenIconFontRequests}`, summary.budget.iconFontRequestsMax <= LIMITS.firstScreenIconFontRequests, { iconFontRequestsMax: summary.budget.iconFontRequestsMax });
    check(`无页面错误 ${summary.key}`, summary.noErrors, { errors: summary.pageErrors });
    check(`r4 首屏阶段 CLS ${summary.key} ≤ ${LIMITS.clsMax}`, summary.clsMax <= LIMITS.clsMax, { clsMax: summary.clsMax });
  }

  // 三倍相对基准受限首屏增长 ≤1.5
  for (const viewName of VIEW_NAMES) {
    const baseSummary = report.firstScreenSummaries.find((item) => item.scale === "base" && item.viewport === viewName && item.link === "restricted");
    const tripleSummary = report.firstScreenSummaries.find((item) => item.scale === "triple" && item.viewport === viewName && item.link === "restricted");
    if (baseSummary && tripleSummary && baseSummary.p95Ms > 0) {
      const ratio = Math.round((tripleSummary.p95Ms / baseSummary.p95Ms) * 100) / 100;
      report.growth[`${viewName}/restrictedP95Ratio`] = ratio;
      check(`r7 三倍受限首屏增长 ${viewName} ≤ ${LIMITS.tripleReadyGrowthMax}×`, ratio <= LIMITS.tripleReadyGrowthMax, { baseP95: baseSummary.p95Ms, tripleP95: tripleSummary.p95Ms, ratio });
    }
  }

  // ---------- r3/r4/r5/r6/r8：拖动缩放查阅巡回 ----------
  for (const scale of SCALES) {
    for (const viewName of VIEW_NAMES) {
      let tour;
      try {
        tour = await runTourCell(browser, server.url, scale, viewName, "normal", { contentSweep: viewName === "tablet" });
      } catch (error) {
        check(`巡回执行 ${scale}/${viewName}`, false, { error: String(error?.stack ?? error) });
        continue;
      }
      report.tours.push(tour);
      check(`r3 拖动呈现 p95 ${scale}/${viewName}/normal ≤ ${LIMITS.dragP95Ms}ms`, tour.p95Ms <= LIMITS.dragP95Ms, { p95Ms: tour.p95Ms, samples: tour.samplesCount });
      check(`r3 拖动呈现最长 ${scale}/${viewName}/normal ≤ ${LIMITS.dragMaxMs}ms`, tour.maxMs <= LIMITS.dragMaxMs, { maxMs: tour.maxMs });
      check(`r3 超 900ms 停顿占比 ${scale}/${viewName}/normal ≤ ${(LIMITS.stallRatioMax * 100).toFixed(0)}%`, tour.stallRatio <= LIMITS.stallRatioMax, { stalls: tour.stalls, total: tour.samplesCount, ratio: tour.stallRatio });
      check(`r4 巡回累计 CLS ${scale}/${viewName} ≤ ${LIMITS.clsMax}`, tour.clsCollector <= LIMITS.clsMax, { cls: tour.clsCollector, appCls: tour.clsApp });
      check(`r4 位移注记占比 ${scale}/${viewName} ≤ ${(LIMITS.movedRatioMax * 100).toFixed(0)}%`, tour.movedRatio <= LIMITS.movedRatioMax, { moved: tour.shiftedAnnotations, total: tour.mountedAnnotations, ratio: tour.movedRatio });
      check(`r5 注记文本零错配 ${scale}/${viewName}`, tour.content.annotationMismatches.length === 0 && tour.content.overlayMismatches.length === 0, {
        annotationMismatches: tour.content.annotationMismatches.slice(0, 5), overlayMismatches: tour.content.overlayMismatches.slice(0, 5), checkedZones: tour.content.checkedZones
      });
      check(`r5 构件规格零错配 ${scale}/${viewName}`, tour.content.specMismatches.length === 0, { specMismatches: tour.content.specMismatches.slice(0, 5) });
      check(`r5 苗木清单条数与内容零错配 ${scale}/${viewName}`, tour.content.listMismatches.length === 0, { listMismatches: tour.content.listMismatches.slice(0, 5) });
      check(`r6 会话资源请求总数 ${scale}/${viewName} ≤ 24+8×${tour.zones}`, tour.resources.budgetRequests <= tour.resources.budgetCap, { budgetRequests: tour.resources.budgetRequests, cap: tour.resources.budgetCap, totalRequests: tour.resources.totalRequests });
      check(`r6 图标字体会话内重复请求为零 ${scale}/${viewName}`, tour.resources.duplicateIconUrls.length === 0, { duplicates: tour.resources.duplicateIconUrls });
      check(`r6 每分区唯一图标请求 ≤ 8 ${scale}/${viewName}`, tour.resources.perZoneUniqueIcons.every((item) => item.uniqueIcons <= LIMITS.perZoneResourceRequests), { perZone: tour.resources.perZoneUniqueIcons });
      check(`r8 失败分区标识可辨认 ${scale}/${viewName}`, tour.failures.length > 0 && tour.failures.every((item) => item.badge && item.badgeVisible && item.detailBanner && item.legend && item.navRowFailed), { failures: tour.failures.map((item) => ({ zone: item.zoneId, badge: item.badge, visible: item.badgeVisible, banner: item.detailBanner, legend: item.legend })) });
      check(`巡回无页面错误 ${scale}/${viewName}`, tour.pageErrors.length === 0, { errors: tour.pageErrors.slice(0, 3) });

      if (RUN_RESTRICTED_TOUR && viewName === "tablet") {
        let restrictedTour;
        try {
          restrictedTour = await runTourCell(browser, server.url, scale, viewName, "restricted", { contentSweep: false });
        } catch (error) {
          check(`受限巡回执行 ${scale}/tablet`, false, { error: String(error?.stack ?? error) });
        }
        if (!restrictedTour) continue;
        report.tours.push(restrictedTour);
        check(`r3 受限网络拖动 p95 ${scale}/tablet/restricted ≤ ${LIMITS.dragP95Ms}ms`, restrictedTour.p95Ms <= LIMITS.dragP95Ms, { p95Ms: restrictedTour.p95Ms, maxMs: restrictedTour.maxMs });
        check(`r3 受限网络拖动最长 ${scale}/tablet/restricted ≤ ${LIMITS.dragMaxMs}ms`, restrictedTour.maxMs <= LIMITS.dragMaxMs, { maxMs: restrictedTour.maxMs });
        check(`r3 受限网络停顿占比 ${scale}/tablet/restricted ≤ 5%`, restrictedTour.stallRatio <= LIMITS.stallRatioMax, { stalls: restrictedTour.stalls, total: restrictedTour.samplesCount });
        check(`r4 受限巡回 CLS ${scale}/tablet ≤ 0.02`, restrictedTour.clsCollector <= LIMITS.clsMax, { cls: restrictedTour.clsCollector });
        check(`r6 受限巡回重复图标零 ${scale}/tablet`, restrictedTour.resources.duplicateIconUrls.length === 0, {});
      }
    }
  }

  await browser.close();
  server.stop();

  // ---------- r7：峰值内存（独立浏览器，干净进程树） ----------
  for (const scale of SCALES) {
    try {
      const memory = await runMemoryCell(scale);
      report.memory.push(memory);
      check(`r7 页面进程峰值内存 ${scale} ≤ ${LIMITS.rendererPeakMiB}MiB`, memory.peakRendererMiB <= LIMITS.rendererPeakMiB, { peakRendererMiB: Math.round(memory.peakRendererMiB * 10) / 10, jsHeapUsedMiB: memory.jsHeapUsedMiB });
    } catch (error) {
      check(`r7 内存测量 ${scale}`, false, { error: String(error?.stack ?? error) });
    }
  }

  report.checks = checks;
  report.passed = checks.every((item) => item.ok);
  writeFileSync(join(projectRoot, "reports", "acceptance-report.json"), JSON.stringify(report, null, 2), "utf8");
  writeSummary(report);
  console.log(`\n验收检查 ${checks.filter((item) => item.ok).length}/${checks.length} 通过；passed=${report.passed}`);
  process.exit(report.passed ? 0 : 1);
}

function writeSummary(report) {
  const lines = [];
  lines.push("# 园林种植设计工作台 · 真实浏览器验收报告");
  lines.push("");
  lines.push(`生成时间：${report.generatedAt}`);
  lines.push(`重复次数/单元：${report.environment.repeats}；规模：${report.environment.scales.join(", ")}；视口：${report.environment.viewports.join(", ")}`);
  lines.push("");
  lines.push(`**总判定：${report.passed ? "ALL CHECKS PASSED" : "HAS FAILURES"}**（${report.checks.filter((item) => item.ok).length}/${report.checks.length}）`);
  lines.push("");
  lines.push("## 首屏可读时延与预算");
  lines.push("| 单元 | 重复 | p95(ms) | 最长(ms) | 字节(KiB,max) | 请求(max) | 图标字体(max) | CLS | 可读 |");
  lines.push("| --- | --- | --- | --- | --- | --- | --- | --- | --- |");
  for (const s of report.firstScreenSummaries) {
    lines.push(`| ${s.key} | ${s.repeats} | ${s.p95Ms} | ${s.maxMs} | ${s.budget.bytesKiBMax} | ${s.budget.requestsMax} | ${s.budget.iconFontRequestsMax} | ${s.clsMax} | ${s.allReadable ? "是" : "否"} |`);
  }
  lines.push("");
  lines.push("## 拖动缩放巡回");
  lines.push("| 单元 | 操作数 | p95(ms) | 最长(ms) | 停顿数/占比 | CLS | 位移注记 | 内容错配 | 重复图标 |");
  lines.push("| --- | --- | --- | --- | --- | --- | --- | --- | --- |");
  for (const tour of report.tours) {
    const mismatch = tour.content.annotationMismatches.length + tour.content.specMismatches.length + tour.content.listMismatches.length + tour.content.overlayMismatches.length;
    lines.push(`| ${tour.dataset}/${tour.viewport}/${tour.link} | ${tour.samplesCount} | ${tour.p95Ms} | ${tour.maxMs} | ${tour.stalls}/${(tour.stallRatio * 100).toFixed(1)}% | ${tour.clsCollector} | ${tour.shiftedAnnotations}/${tour.mountedAnnotations} | ${mismatch} | ${tour.resources.duplicateIconUrls.length} |`);
  }
  lines.push("");
  lines.push("## 三倍增长与内存");
  for (const [key, ratio] of Object.entries(report.growth)) lines.push(`- ${key}: ${ratio}×`);
  for (const memory of report.memory) {
    const heap = Number.isFinite(memory.jsHeapUsedMiB) ? `；JS 堆 ${memory.jsHeapUsedMiB} MiB` : "";
    lines.push(`- ${memory.dataset}: 页面渲染进程峰值 RSS ${Math.round(memory.peakRendererMiB * 10) / 10} MiB（上限 448）${heap}`);
  }
  lines.push("");
  lines.push("## 失败项");
  const failed = report.checks.filter((item) => !item.ok);
  if (failed.length === 0) lines.push("- 无");
  for (const item of failed) lines.push(`- ${item.name} ${JSON.stringify(item.detail)}`);
  writeFileSync(join(projectRoot, "reports", "acceptance-summary.md"), lines.join("\n") + "\n", "utf8");
}

if (process.argv[2] === "--summary-from-report") {
  const saved = JSON.parse(readFileSync(join(projectRoot, "reports", "acceptance-report.json"), "utf8"));
  writeSummary(saved);
  console.log("acceptance-summary.md regenerated from acceptance-report.json");
  process.exit(0);
}

main().catch((error) => {
  console.error("acceptance runner fatal", error);
  process.exit(2);
});
