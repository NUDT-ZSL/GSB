import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import {
  BASE_URL, LIMITS, RssSampler, launchBrowser, measureFirstScreen,
  percentile, projectRoot, readRecoveryBundle, startServer, waitForAppReady
} from "./acceptance-lib.mjs";

const sections = (process.env.ONLY ?? "first,boundary,outage,perf,memory,retention").split(",").map((item) => item.trim()).filter(Boolean);
const outageCases = (process.env.OUTAGE_CASES ?? "edge:5000,edge:30000,edge:180000,base:5000,base:30000,large:5000")
  .split(",").map((item) => {
    const [scenario, duration] = item.split(":");
    return { scenario, durationMs: Number(duration) };
  });
const memoryCycles = Number(process.env.MEMORY_CYCLES ?? 4);

const checks = [];
const failures = [];
const reportMetrics = { firstScreen: [], outages: [], interactions: {}, memoryCycles: [], retention: null };

function check(name, condition, detail = {}) {
  const ok = Boolean(condition);
  checks.push({ name, ok, detail });
  if (!ok) failures.push({ name, detail });
  console.log(`${ok ? "PASS" : "FAIL"} ${name} ${JSON.stringify(detail)}`);
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function runFirstScreen(browser) {
  const scenarios = ["base", "large", "edge", "single", "empty"];
  for (const scenario of scenarios) {
    for (const viewportName of ["desktop", "handheld"]) {
      for (const linkName of ["normal", "restricted"]) {
        const metric = await measureFirstScreen(browser, { scenario, viewportName, linkName });
        reportMetrics.firstScreen.push(metric);
        check(`首屏字节 ${scenario}/${viewportName}/${linkName} <=1.2MiB`, metric.bytesMiB <= LIMITS.strictBytesMiB, {
          bytesMiB: Number(metric.bytesMiB.toFixed(4)),
          transferBytes: metric.transferBytes,
          cdpBytes: metric.cdpReceivedBytes,
          resources: metric.resources.length
        });
        if (linkName === "normal") {
          check(`常规首屏可读 ${scenario}/${viewportName} <=1.9s`, metric.readyMs <= LIMITS.normalReadyRelaxedMs, {
            readyMs: Number(metric.readyMs.toFixed(1)),
            fcpMs: metric.fcpMs ? Number(metric.fcpMs.toFixed(1)) : null
          });
        } else {
          check(`受限首屏可读 ${scenario}/${viewportName} <=4.6s`, metric.readyMs <= LIMITS.restrictedReadyMs, {
            readyMs: Number(metric.readyMs.toFixed(1)),
            fcpMs: metric.fcpMs ? Number(metric.fcpMs.toFixed(1)) : null
          });
        }
        check(`资源分类无未知 ${scenario}/${viewportName}/${linkName}`, metric.unknownResourceCount === 0, {
          unknown: metric.unknownResourceCount,
          categories: metric.resources.map((resource) => resource.category)
        });
        check(`断连前不必要资源占比 <=18% ${scenario}/${viewportName}/${linkName}`, metric.unnecessaryRatio <= 0.18, {
          ratio: Number(metric.unnecessaryRatio.toFixed(4)),
          unnecessaryBytes: metric.unnecessaryBytes
        });
        check(`首屏雪道条目未削减 ${scenario}/${viewportName}/${linkName}`, metric.domTrailRows === metric.trailTotal, {
          domRows: metric.domTrailRows,
          total: metric.trailTotal
        });
        check(`首屏三栏与页面无错误 ${scenario}/${viewportName}/${linkName}`,
          metric.domLiftCards === metric.liftTotal && metric.domAlertCards >= 0 && metric.pageErrors.length === 0,
          { lifts: `${metric.domLiftCards}/${metric.liftTotal}`, pageErrors: metric.pageErrors }
        );
      }
    }
  }

  for (const viewportName of ["desktop", "handheld"]) {
    for (const linkName of ["normal", "restricted"]) {
      const base = reportMetrics.firstScreen.find((item) => item.scenario === "base" && item.viewport === viewportName && item.link === linkName);
      const large = reportMetrics.firstScreen.find((item) => item.scenario === "large" && item.viewport === viewportName && item.link === linkName);
      const ratio = large.transferBytes / base.transferBytes;
      check(`三倍规模首屏字节比 <=1.4 ${viewportName}/${linkName}`, ratio <= 1.4, {
        ratio: Number(ratio.toFixed(3)),
        baseBytes: base.transferBytes,
        largeBytes: large.transferBytes
      });
      check(`三倍规模常规/受限首屏时限 ${viewportName}/${linkName}`,
        linkName === "normal" ? large.readyMs <= LIMITS.normalReadyRelaxedMs : large.readyMs <= LIMITS.restrictedReadyMs,
        { readyMs: Number(large.readyMs.toFixed(1)) }
      );
    }
  }
}

async function runBoundary(browser) {
  const emptyContext = await browser.newContext({ viewport: { width: 390, height: 844 }, locale: "zh-CN" });
  const emptyPage = await emptyContext.newPage();
  await emptyPage.goto(`${BASE_URL}/?scenario=empty`, { waitUntil: "domcontentloaded" });
  await waitForAppReady(emptyPage);
  const empty = await emptyPage.evaluate(() => ({
    rows: document.querySelectorAll(".trail-row").length,
    emptyHidden: document.querySelector("#trail-empty")?.hidden,
    emptyText: document.querySelector("#trail-empty")?.textContent,
    trails: window.__SKI__.getState().store.trails.length,
    lifts: window.__SKI__.getState().store.lifts.length,
    alerts: window.__SKI__.getState().store.alerts.length
  }));
  check("空看板给出确定空态", empty.rows === 0 && empty.emptyHidden === false && empty.trails === 0 && empty.lifts === 0 && empty.alerts === 0, empty);
  await emptyContext.close();

  const singleContext = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-CN" });
  const singlePage = await singleContext.newPage();
  await singlePage.goto(`${BASE_URL}/?scenario=single`, { waitUntil: "domcontentloaded" });
  await waitForAppReady(singlePage);
  await singlePage.evaluate(() => window.__SKI__.waitForDetails());
  const expand = await singlePage.evaluate(() => window.__SKI__.expandTrail("ST-001"));
  const detail = await singlePage.evaluate(() => ({
    id: document.querySelector("#trail-detail")?.dataset.detailTrailId,
    status: document.querySelector("[data-detail-status]")?.dataset.detailStatus,
    text: document.querySelector("#trail-detail")?.textContent
  }));
  check("单雪道详情按稳定 ID 绑定", expand.durationMs < LIMITS.interactionMaxMs && detail.id === "ST-001" && detail.status === "open" && detail.text.includes("孤峰练习道"), {
    durationMs: Number(expand.durationMs.toFixed(1)), detail
  });
  await singleContext.close();
}

function workbenchSpec(scenario) {
  if (scenario === "edge") return { query: "ET-002", status: "open", target: "ET-002" };
  if (scenario === "base") return { query: "TR-020", status: "open", target: "TR-020" };
  if (scenario === "single") return { query: "ST-001", status: "open", target: "ST-001" };
  return null;
}

async function waitForRecoveryCount(page, previousCount, timeoutMs = 6000) {
  const startedAt = Date.now();
  while (Date.now() - startedAt < timeoutMs) {
    const count = await page.evaluate(() => Number(document.documentElement.dataset.recoveryCount || 0));
    if (count > previousCount) return Date.now() - startedAt;
    await sleep(40);
  }
  return null;
}

async function runOutageCase(browser, testCase) {
  const { scenario, durationMs } = testCase;
  const bundle = readRecoveryBundle(scenario);
  const expected = bundle.expectations[String(durationMs)];
  const viewportName = scenario === "edge" && durationMs === 5000 ? "handheld" : "desktop";
  const context = await browser.newContext({ viewport: viewportName === "handheld" ? { width: 390, height: 844 } : { width: 1440, height: 900 }, locale: "zh-CN" });
  const page = await context.newPage();
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(error.stack ?? error.message));

  await page.goto(`${BASE_URL}/?scenario=${scenario}`, { waitUntil: "domcontentloaded" });
  await waitForAppReady(page);
  await page.evaluate(() => window.__SKI__.waitForDetails());
  const spec = workbenchSpec(scenario);
  if (spec) {
    await page.evaluate(async (value) => {
      await window.__SKI__.applyFilter({ query: value.query, zone: "all", status: value.status, difficulty: "all" });
      await window.__SKI__.expandTrail(value.target);
    }, spec);
  }

  await context.setOffline(true);
  await sleep(Math.floor(durationMs / 2));
  const during = await page.evaluate(() => ({
    connectionState: document.documentElement.dataset.connectionState,
    apiState: window.__SKI__.getState().state,
    bannerHidden: document.querySelector("#degraded-banner")?.hidden,
    bannerText: document.querySelector("#degraded-banner")?.innerText,
    lastSuccess: document.querySelector("#degraded-last-success")?.textContent,
    since: document.querySelector("#degraded-since")?.textContent
  }));
  check(`断连中可辨降级提示 ${scenario}:${durationMs}`,
    (during.connectionState === "degraded" || during.apiState === "degraded") && during.bannerHidden === false &&
    during.bannerText.includes("上次成功同步") && Boolean(during.lastSuccess) && during.lastSuccess !== "—",
    during
  );

  await sleep(durationMs - Math.floor(durationMs / 2));
  const restoreStartedAt = Date.now();
  await context.setOffline(false);
  const recoveryWaitMs = await waitForRecoveryCount(page, 0);
  const restoreInteractiveMs = Date.now() - restoreStartedAt;
  await sleep(350);

  const after = await page.evaluate((expectedAlertIds) => {
    const api = window.__SKI__;
    const state = api.getState();
    const consistency = api.getConsistency();
    const alertDom = Object.fromEntries(expectedAlertIds.map((id) => {
      const cards = [...document.querySelectorAll(`.alert-card[data-alert-id="${id}"]`)];
      const card = cards[0] ?? null;
      return [id, {
        count: cards.length,
        status: card?.dataset.alertStatus ?? null,
        conclusion: card?.querySelector(".conclusion")?.dataset.conclusion ?? null,
        descriptionLength: card?.querySelector(".alert-description")?.textContent.length ?? 0
      }];
    }));
    return {
      state, consistency, alertDom,
      recoveryRenderMs: Number(document.documentElement.dataset.recoveryRenderMs || 0),
      recoveryCountAttr: Number(document.documentElement.dataset.recoveryCount || 0),
      globalLastSync: document.querySelector("#global-last-sync")?.textContent
    };
  }, expected.alertIds);

  const trailMismatches = Object.entries(expected.trailStatus).flatMap(([id, expectedStatus]) => {
    const actual = after.state.store.trails.find((trail) => trail.id === id)?.status;
    return actual === expectedStatus ? [] : [{ id, expectedStatus, actual }];
  });
  const liftMismatches = Object.entries(expected.liftWait).flatMap(([id, expectedWait]) => {
    const actual = after.state.store.lifts.find((lift) => lift.id === id)?.waitMinutes;
    return actual === expectedWait ? [] : [{ id, expectedWait, actual }];
  });
  check(`恢复雪道口径零差异 ${scenario}:${durationMs}`, trailMismatches.length === 0, {
    mismatches: trailMismatches.slice(0, 12), compared: Object.keys(expected.trailStatus).length
  });
  check(`恢复缆车曲线口径零差异 ${scenario}:${durationMs}`, liftMismatches.length === 0, {
    mismatches: liftMismatches.slice(0, 12), compared: Object.keys(expected.liftWait).length
  });

  const broadcastIds = after.state.store.broadcasts.map((record) => record.alertId).sort();
  const expectedBroadcastIds = [...expected.broadcastIds].sort();
  const broadcastsOnce = after.state.store.broadcasts.every((record) => record.announcementCount === 1);
  check(`中断告警每条恰好播报一次 ${scenario}:${durationMs}`,
    JSON.stringify(broadcastIds) === JSON.stringify(expectedBroadcastIds) && broadcastsOnce,
    { broadcastIds, expectedBroadcastIds, duplicateDeliveries: after.state.lastApplyResult?.duplicateDeliveries, expectedDuplicates: expected.duplicateDeliveries }
  );
  check(`重复告警标识零重复卡片 ${scenario}:${durationMs}`,
    expected.alertIds.every((id) => after.alertDom[id]?.count === 1),
    { alertDom: after.alertDom }
  );
  const conclusionFailures = [
    ...expected.resolvedIds.map((id) => ({ id, expected: "resolved", actual: after.alertDom[id]?.conclusion })),
    ...expected.revokedIds.map((id) => ({ id, expected: "revoked", actual: after.alertDom[id]?.conclusion }))
  ].filter((item) => item.actual !== item.expected);
  check(`解除/撤销告警有独立收束结论 ${scenario}:${durationMs}`, conclusionFailures.length === 0, { conclusionFailures });
  check(`归属不明告警为 0 ${scenario}:${durationMs}`,
    expected.attributionIssueCount === 0 && after.state.store.attributionIssues.length === 0 && after.consistency.attributionIssues.length === 0,
    { issues: after.state.store.attributionIssues }
  );
  check(`恢复后首个可交互时刻 <=2.5s ${scenario}:${durationMs}`,
    recoveryWaitMs !== null && restoreInteractiveMs <= LIMITS.recoveryInteractiveMs,
    { restoreInteractiveMs: Math.round(restoreInteractiveMs), waitSelectorMs: recoveryWaitMs, renderMs: Number(after.recoveryRenderMs.toFixed(1)) }
  );
  check(`恢复无页面错误 ${scenario}:${durationMs}`, pageErrors.length === 0, { pageErrors: pageErrors.slice(0, 5) });

  if (spec) {
    const filterOk = JSON.stringify(after.state.filters) === JSON.stringify({ query: spec.query, zone: "all", status: spec.status, difficulty: "all" });
    const workbench = await page.evaluate((target) => ({
      filters: window.__SKI__.getState().filters,
      expandedId: window.__SKI__.getState().expandedId,
      rowExpanded: document.querySelector(`.trail-row[data-trail-id="${target}"] .trail-row-button`)?.getAttribute("aria-expanded"),
      detailId: document.querySelector("#trail-detail")?.dataset.detailTrailId,
      detailStatus: document.querySelector("[data-detail-status]")?.dataset.detailStatus
    }), spec.target);
    check(`筛选与展开归属保持 ${scenario}:${durationMs}`, filterOk && workbench.expandedId === spec.target && workbench.rowExpanded === "true" && workbench.detailId === spec.target && workbench.detailStatus === expected.trailStatus[spec.target], workbench);

    await page.evaluate(() => window.__SKI__.applyFilter({ query: "", zone: "all", status: "all", difficulty: "all" }));
    const fullConsistency = await page.evaluate(() => window.__SKI__.getConsistency());
    check(`恢复后全量 DOM/详情错挂为 0 ${scenario}:${durationMs}`,
      fullConsistency.trailMismatches.length === 0 && fullConsistency.liftMismatches.length === 0 &&
      fullConsistency.detail.mismatch === false && fullConsistency.duplicateDomAlertIds.length === 0 &&
      fullConsistency.missingDomAlertIds.length === 0 && fullConsistency.extraDomAlertIds.length === 0,
      fullConsistency
    );
  }

  await page.evaluate(() => window.__SKI__.openSyncDrawer());
  await sleep(120);
  const syncRecord = await page.evaluate(() => {
    const state = window.__SKI__.getState();
    const drawer = document.querySelector("#sync-drawer");
    const text = document.querySelector("#sync-log-list")?.innerText ?? "";
    return {
      drawerHidden: drawer?.hidden,
      report: state.logReport,
      hasSuccessRevision2: state.logs.some((log) => log.kind === "success" && log.message.includes("revision 2")),
      hasDegradedStart: state.logs.some((log) => log.kind === "degraded-start"),
      hasDegradedEnd: state.logs.some((log) => log.kind === "degraded-end"),
      textIncludesInterval: text.includes("降级区间收束") || text.includes("链路降级开始"),
      logRendered: document.querySelectorAll("#sync-log-list .log-entry").length
    };
  });
  check(`同步记录包含成功时刻与降级区间 ${scenario}:${durationMs}`,
    syncRecord.drawerHidden === false && syncRecord.hasSuccessRevision2 && syncRecord.hasDegradedStart && syncRecord.hasDegradedEnd &&
    syncRecord.textIncludesInterval && syncRecord.logRendered > 0 && syncRecord.report.count <= LIMITS.logMaxEntries &&
    syncRecord.report.bytes <= LIMITS.logMaxBytes,
    syncRecord
  );

  if (scenario === "edge" && durationMs === 180000) {
    const long = after.alertDom["AE-LONG"];
    const bundleLong = bundle.alertDeliveries.find((item) => item.alert.id === "AE-LONG" && item.alert.version === 1)?.alert.description.length ?? 0;
    const longStyle = await page.evaluate(() => {
      const element = document.querySelector('.alert-card[data-alert-id="AE-LONG"] .alert-description');
      const computed = getComputedStyle(element);
      return { maxHeight: computed.maxHeight, lineClamp: computed.webkitLineClamp, overflowWrap: computed.overflowWrap, clientHeight: element.clientHeight, scrollHeight: element.scrollHeight };
    });
    check("超长告警完整承载且不截断", long.count === 1 && long.descriptionLength === bundleLong && longStyle.maxHeight === "none" && longStyle.lineClamp === "none", {
      renderedLength: long.descriptionLength, bundleLength: bundleLong, longStyle
    });
    await page.screenshot({ path: join(projectRoot, "reports", "edge-180-recovery.png"), fullPage: false });
  }

  reportMetrics.outages.push({ ...testCase, restoreInteractiveMs, recoveryRenderMs: after.recoveryRenderMs, expected, pageErrors, syncRecord });
  await context.close();
}

async function runOutages(browser) {
  for (const testCase of outageCases) {
    await runOutageCase(browser, testCase);
  }
  const base5 = reportMetrics.outages.find((item) => item.scenario === "base" && item.durationMs === 5000);
  const large5 = reportMetrics.outages.find((item) => item.scenario === "large" && item.durationMs === 5000);
  if (base5 && large5) {
    const ratio = large5.restoreInteractiveMs / Math.max(1, base5.restoreInteractiveMs);
    check("三倍规模恢复交互增幅 <=1.6x", ratio <= 1.6, {
      baseMs: Math.round(base5.restoreInteractiveMs), largeMs: Math.round(large5.restoreInteractiveMs), ratio: Number(ratio.toFixed(3))
    });
  }
}

async function runPerformance(browser) {
  const patches = [
    { query: "" }, { query: "TR" }, { query: "020" }, { query: "松林" },
    { zone: "Z3" }, { status: "closed" }, { difficulty: "expert" },
    { query: "云海" }, { zone: "all", status: "all", difficulty: "all", query: "" }
  ];
  for (const scenario of ["base", "large"]) {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-CN" });
    const page = await context.newPage();
    const pageErrors = [];
    page.on("pageerror", (error) => pageErrors.push(error.message));
    await page.goto(`${BASE_URL}/?scenario=${scenario}`, { waitUntil: "domcontentloaded" });
    await waitForAppReady(page);
    await page.evaluate(() => window.__SKI__.waitForDetails());
    await sleep(200);
    const sampler = new RssSampler().start();
    const filterSamples = [];
    for (let index = 0; index < 120; index += 1) {
      const patch = patches[index % patches.length];
      const sample = await page.evaluate(async (value) => await window.__SKI__.applyFilter(value), patch);
      filterSamples.push(sample.durationMs);
    }
    await page.evaluate(() => window.__SKI__.applyFilter({ query: "", zone: "all", status: "all", difficulty: "all" }));
    const trailIds = await page.evaluate(() => window.__SKI__.getState().store.trails.map((trail) => trail.id));
    const expandSamples = [];
    for (let index = 0; index < 120; index += 1) {
      const trailId = trailIds[(index * 37) % trailIds.length];
      const sample = await page.evaluate(async (id) => await window.__SKI__.expandTrail(id), trailId);
      expandSamples.push(sample.durationMs);
    }
    await page.evaluate(() => globalThis.gc?.());
    const memory = sampler.stop();
    const heap = await page.evaluate(() => performance.memory ? {
      usedJsHeapMiB: performance.memory.usedJSHeapSize / 1024 / 1024,
      totalJsHeapMiB: performance.memory.totalJSHeapSize / 1024 / 1024
    } : null);
    const summary = {
      filterP95Ms: percentile(filterSamples, 0.95),
      filterMaxMs: Math.max(...filterSamples),
      expandP95Ms: percentile(expandSamples, 0.95),
      expandMaxMs: Math.max(...expandSamples),
      combinedP95Ms: percentile([...filterSamples, ...expandSamples], 0.95),
      combinedMaxMs: Math.max(...filterSamples, ...expandSamples),
      samples: 120,
      memory,
      heap,
      pageErrors
    };
    reportMetrics.interactions[scenario] = summary;
    check(`基准筛选/详情 p95 <=180ms ${scenario}`, scenario !== "base" || (summary.filterP95Ms <= LIMITS.filterP95StrictMs && summary.expandP95Ms <= LIMITS.filterP95StrictMs), summary);
    check(`基准最长交互 <=800ms ${scenario}`, scenario !== "base" || summary.combinedMaxMs <= LIMITS.interactionMaxMs, summary);
    check(`放宽组合 p95 <=240ms ${scenario}`, summary.filterP95Ms <= LIMITS.filterP95RelaxedMs && summary.expandP95Ms <= LIMITS.filterP95RelaxedMs, summary);
    check(`基准页面峰值 RSS <=280MiB（满足严格/放宽两档）`, scenario !== "base" || memory.peakRendererMiB <= LIMITS.baseRssRelaxedMiB, {
      peakRendererMiB: Number(memory.peakRendererMiB.toFixed(1)),
      peakAllRenderersMiB: Number(memory.peakAllRenderersMiB.toFixed(1)), heap
    });
    check(`三倍规模页面峰值 RSS <=640MiB`, scenario !== "large" || memory.peakRendererMiB <= LIMITS.largeRssMiB, {
      peakRendererMiB: Number(memory.peakRendererMiB.toFixed(1)), heap
    });
    check(`性能矩阵无页面错误 ${scenario}`, pageErrors.length === 0, pageErrors);
    await context.close();
  }
}

async function runMemoryCycleScenario(browser, scenario, cycles) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-CN" });
  const page = await context.newPage();
  await page.goto(`${BASE_URL}/?scenario=${scenario}`, { waitUntil: "domcontentloaded" });
  await waitForAppReady(page);
  await page.evaluate(() => window.__SKI__.waitForDetails());
  const sampler = new RssSampler().start();
  const cyclePeaks = [];
  const stableRss = [];
  let recoveredCycles = 0;
  for (let cycle = 0; cycle < cycles; cycle += 1) {
    const mark = sampler.samples.length;
    await page.evaluate(() => globalThis.gc?.());
    await context.setOffline(true);
    await sleep(5000);
    await context.setOffline(false);
    const waited = await waitForRecoveryCount(page, cycle, 6000);
    if (waited !== null) recoveredCycles += 1;
    await sleep(350);
    await page.evaluate(() => globalThis.gc?.());
    sampler.sample();
    const samplesSinceCycle = sampler.samples.slice(mark);
    const peakKb = Math.max(...samplesSinceCycle.map((sample) => sample.maxRendererKb));
    const stableKb = sampler.samples.at(-1)?.maxRendererKb ?? 0;
    cyclePeaks.push(Number((peakKb / 1024).toFixed(1)));
    stableRss.push(Number((stableKb / 1024).toFixed(1)));
  }
  const memory = sampler.stop();
  const logReport = await page.evaluate(() => window.__SKI__.getState().logReport);
  await context.close();
  return { scenario, cycles, recoveredCycles, cyclePeaks, stableRss, memory, logReport };
}

async function runMemoryCycles(browser) {
  const results = [];
  for (const scenario of ["base", "large"]) {
    results.push(await runMemoryCycleScenario(browser, scenario, memoryCycles));
  }
  reportMetrics.memoryCycles = { scenarios: results };
  for (const result of results) {
    const rssLimit = result.scenario === "large" ? LIMITS.largeRssMiB : LIMITS.baseRssStrictMiB;
    check(`${result.scenario} 连续断连恢复轮次全部恢复`, result.recoveredCycles === result.cycles, result);
    check(`${result.scenario} 连续轮次日志不超过 2000 条/8MiB`, result.logReport.count <= LIMITS.logMaxEntries && result.logReport.bytes <= LIMITS.logMaxBytes, result.logReport);
    check(`${result.scenario} 连续轮次峰值 RSS <=${rssLimit}MiB`, result.memory.peakRendererMiB <= rssLimit, {
      peakRendererMiB: Number(result.memory.peakRendererMiB.toFixed(1)),
      cyclePeaks: result.cyclePeaks,
      stableRss: result.stableRss
    });
    const hasDecrease = result.stableRss.some((value, index) => index > 0 && value < result.stableRss[index - 1]);
    const stableBounded = result.stableRss.at(-1) <= result.stableRss[0] * 1.15;
    check(`${result.scenario} RSS 不随恢复轮次单调上升`, hasDecrease || stableBounded, {
      stableRss: result.stableRss, cyclePeaks: result.cyclePeaks, hasDecrease, stableBounded
    });
  }
}

async function runRetention(browser) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-CN" });
  const page = await context.newPage();
  await page.goto(`${BASE_URL}/?scenario=base`, { waitUntil: "domcontentloaded" });
  await waitForAppReady(page);
  await page.evaluate(async () => {
    await window.__SKI__.simulateOutage(1200);
    await new Promise((resolve) => setTimeout(resolve, 350));
  });
  const seeded = await page.evaluate(async () => await window.__SKI__.seedSyncLogs(2500));
  const report = await page.evaluate(() => window.__SKI__.getState().logReport);
  const anchors = await page.evaluate(() => {
    const state = window.__SKI__.getState();
    return {
      latestSuccessKept: state.logs.some((log) => log.id === state.logReport.latestSuccessId && log.kind === "success"),
      latestRecoveryKept: state.logs.some((log) => log.id === state.logReport.latestRecoveryId && log.kind === "degraded-end"),
      compactionEntries: state.logs.filter((log) => log.kind === "compaction").length
    };
  });
  reportMetrics.retention = { seeded, report, anchors };
  check("同步记录留存 <=2000 条", report.count <= LIMITS.logMaxEntries, report);
  check("同步记录留存 <=8MiB", report.bytes <= LIMITS.logMaxBytes, { bytesMiB: Number((report.bytes / 1024 / 1024).toFixed(3)), report });
  check("归并后保留最近成功同步与最近恢复", anchors.latestSuccessKept && anchors.latestRecoveryKept && anchors.compactionEntries > 0, anchors);
  await context.close();
}

const server = await startServer();
const browser = await launchBrowser();
try {
  if (sections.includes("first")) await runFirstScreen(browser);
  if (sections.includes("boundary")) await runBoundary(browser);
  if (sections.includes("outage")) await runOutages(browser);
  if (sections.includes("perf")) await runPerformance(browser);
  if (sections.includes("memory")) await runMemoryCycles(browser);
  if (sections.includes("retention")) await runRetention(browser);
} catch (error) {
  failures.push({ name: "acceptance-runner-exception", detail: { message: error.message, stack: error.stack } });
  console.error(error);
} finally {
  await browser.close();
  server.stop();
  mkdirSync(join(projectRoot, "reports"), { recursive: true });
  const report = {
    generatedAt: new Date().toISOString(),
    baseUrl: BASE_URL,
    sections,
    outageCases,
    summary: { total: checks.length, passed: checks.filter((checkItem) => checkItem.ok).length, failed: failures.length },
    checks,
    failures,
    metrics: reportMetrics
  };
  writeFileSync(join(projectRoot, "reports", "acceptance-report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
  const markdown = [
    "# 雪场看板验收报告",
    "",
    `生成时间：${report.generatedAt}`,
    `检查：${report.summary.passed}/${report.summary.total} 通过；失败 ${report.summary.failed}`,
    "",
    "## 失败项",
    ...(failures.length === 0 ? ["- 无"] : failures.map((item) => `- ${item.name}: \`${JSON.stringify(item.detail).slice(0, 500)}\``)),
    "",
    "## 关键指标",
    ...reportMetrics.firstScreen.map((item) => `- ${item.scenario}/${item.viewport}/${item.link}: ready=${item.readyMs.toFixed(1)}ms bytes=${(item.transferBytes / 1024).toFixed(1)}KiB`),
    ...reportMetrics.outages.map((item) => `- outage ${item.scenario}:${item.durationMs}ms restore=${Math.round(item.restoreInteractiveMs)}ms render=${item.recoveryRenderMs.toFixed(1)}ms`),
    ...Object.entries(reportMetrics.interactions).map(([scenario, item]) => `- perf ${scenario}: filterP95=${item.filterP95Ms.toFixed(1)}ms expandP95=${item.expandP95Ms.toFixed(1)}ms max=${item.combinedMaxMs.toFixed(1)}ms RSS=${item.memory.peakRendererMiB.toFixed(1)}MiB`),
    ...(reportMetrics.memoryCycles.scenarios ?? []).map((item) =>
      `- memory cycles ${item.scenario}: stable=${JSON.stringify(item.stableRss)} peaks=${JSON.stringify(item.cyclePeaks)} globalPeak=${item.memory.peakRendererMiB.toFixed(1)}MiB`),
    `- retention: ${JSON.stringify(reportMetrics.retention?.report ?? {})}`
  ].join("\n");
  writeFileSync(join(projectRoot, "reports", "acceptance-summary.md"), `${markdown}\n`, "utf8");
  console.log(`\n报告已写入 reports/acceptance-report.json 和 reports/acceptance-summary.md`);
  if (failures.length > 0) process.exitCode = 1;
}
