import { spawn } from "node:child_process";
import { existsSync, readFileSync, readdirSync, rmSync } from "node:fs";
import { mkdir, writeFile } from "node:fs/promises";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const port = Number(process.env.ACCEPT_PORT ?? 4191);
const baseUrl = `http://127.0.0.1:${port}`;
const chromePath = process.env.CHROME_PATH ?? "/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome";
const browserLibs = "/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu";
const failures = [];

function check(condition, message, details) {
  if (!condition) {
    failures.push({ message, details: details ?? null });
    console.error(`FAIL: ${message}`, details ?? "");
  }
}

function browserEnv() {
  const env = {
    ...process.env,
    HOME: "/home/liang",
    XDG_DATA_HOME: "/home/liang/.local/share",
  };
  if (existsSync(browserLibs)) {
    env.LD_LIBRARY_PATH = `${browserLibs}:${env.LD_LIBRARY_PATH ?? ""}`;
  }
  return env;
}

function percentile(values, ratio) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((left, right) => left - right);
  return sorted[Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * ratio) - 1))];
}

function rounded(value, digits = 2) {
  return Number(value.toFixed(digits));
}

function startServer() {
  const server = spawn(process.execPath, ["scripts/serve.mjs", `--port=${port}`, "--root=dist"], {
    cwd: root,
    stdio: ["ignore", "pipe", "pipe"],
  });
  server.stdout.on("data", (chunk) => process.stdout.write(`[serve] ${chunk}`));
  server.stderr.on("data", (chunk) => process.stderr.write(`[serve] ${chunk}`));
  return server;
}

async function waitForServer() {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    try {
      const response = await fetch(`${baseUrl}/__health`);
      if (response.ok) return;
    } catch {
      // Server is starting.
    }
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 100));
  }
  throw new Error("static server did not become healthy");
}

async function waitReady(page) {
  await page.waitForSelector('html[data-app-ready="true"]', { timeout: 15_000 });
  await page.evaluate(() => new Promise((resolvePromise) => requestAnimationFrame(() => resolvePromise())));
}

const networks = {
  normal: { label: "常规网络", latency: 5, downloadThroughput: 3_750_000, uploadThroughput: 1_250_000 },
  shared: { label: "工坊共享网络", latency: 140, downloadThroughput: 250_000, uploadThroughput: 125_000 },
};

const viewports = {
  desktop: { label: "桌面 1440×900", width: 1440, height: 900 },
  tablet: { label: "触屏平板 1024×768", width: 1024, height: 768, hasTouch: true },
};

async function throttle(page, network) {
  const session = await page.context().newCDPSession(page);
  await session.send("Network.enable");
  await session.send("Network.setCacheDisabled", { cacheDisabled: true });
  await session.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: network.latency,
    downloadThroughput: network.downloadThroughput,
    uploadThroughput: network.uploadThroughput,
  });
  return session;
}

async function measureFirstScreen(browser, viewportName, profile, networkName) {
  const viewport = viewports[viewportName];
  const network = networks[networkName];
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    hasTouch: Boolean(viewport.hasTouch),
  });
  const page = await context.newPage();
  await page.addInitScript(() => {
    window.__roastCls = 0;
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (!entry.hadRecentInput) window.__roastCls += entry.value;
      }
    }).observe({ type: "layout-shift", buffered: true });
  });
  const session = await throttle(page, network);
  let bytes = 0;
  session.on("Network.dataReceived", (event) => {
    bytes += event.dataLength;
  });
  const startedAt = Date.now();
  await page.goto(`${baseUrl}/?sample=${profile}`, { waitUntil: "domcontentloaded" });
  await waitReady(page);
  await page.waitForTimeout(160);
  const values = await page.evaluate(() => ({
    readyMs: Number(document.documentElement.dataset.firstRenderAt ?? 0),
    cls: window.__roastCls,
    domRows: document.querySelectorAll(".roast-row").length,
    headerVisible: Boolean(document.querySelector(".table-header-row")),
    sampleCount: window.__ROAST__.snapshot().sampleCount,
    fcpMs: performance.getEntriesByType("paint").find((entry) => entry.name === "first-contentful-paint")?.startTime ?? 0,
  }));
  const wallReadyMs = Date.now() - startedAt;
  await context.close();
  return {
    viewport: viewportName,
    viewportLabel: viewport.label,
    profile,
    network: networkName,
    networkLabel: network.label,
    wallReadyMs,
    bytes,
    ...values,
  };
}

async function installProbe(page) {
  await page.evaluate(() => {
    const probe = {
      gaps: [],
      focusEvents: [],
      frameHandle: 0,
      lastAt: 0,
      running: false,
      start() {
        this.gaps = [];
        this.focusEvents = [];
        this.lastAt = performance.now();
        this.running = true;
        const tick = (now) => {
          if (!this.running) return;
          this.gaps.push(now - this.lastAt);
          this.lastAt = now;
          this.frameHandle = requestAnimationFrame(tick);
        };
        this.frameHandle = requestAnimationFrame(tick);
      },
      stop() {
        this.running = false;
        cancelAnimationFrame(this.frameHandle);
        return [...this.gaps];
      },
    };
    window.__roastProbe = probe;
    document.addEventListener(
      "focusin",
      (event) => {
        const row = event.target?.closest?.(".roast-row");
        if (row) {
          probe.focusEvents.push({ t: performance.now(), id: row.dataset.batchId, index: Number(row.dataset.rowIndex) });
        }
      },
      true,
    );
  });
}

const navigationCases = [
  { viewport: "desktop", profile: "single", start: 0, moves: 24, frameCheck: false },
  { viewport: "desktop", profile: "base", start: 0, moves: 120, frameCheck: true },
  { viewport: "desktop", profile: "base", start: 2400, moves: 120, frameCheck: true },
  { viewport: "desktop", profile: "triple", start: 0, moves: 120, frameCheck: true },
  { viewport: "desktop", profile: "triple", start: 6000, moves: 120, frameCheck: true },
  { viewport: "tablet", profile: "single", start: 0, moves: 24, frameCheck: false },
  { viewport: "tablet", profile: "base", start: 0, moves: 120, frameCheck: true },
  { viewport: "tablet", profile: "base", start: 2400, moves: 120, frameCheck: true },
  { viewport: "tablet", profile: "triple", start: 0, moves: 120, frameCheck: true },
  { viewport: "tablet", profile: "triple", start: 6000, moves: 120, frameCheck: true },
];

async function runNavigationCase(browser, config) {
  const viewport = viewports[config.viewport];
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    hasTouch: Boolean(viewport.hasTouch),
  });
  const page = await context.newPage();
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(String(error)));
  await page.goto(`${baseUrl}/?sample=${config.profile}`, { waitUntil: "domcontentloaded" });
  await waitReady(page);
  await page.waitForTimeout(120);
  await installProbe(page);
  await page.evaluate((startIndex) => {
    window.__ROAST__.navigate(startIndex, { focus: true, placement: "center", reason: "acceptance-start" });
  }, config.start);
  await page.waitForTimeout(160);
  const beforeCount = await page.evaluate(() => window.__ROAST__.snapshot().timings.length);
  await page.evaluate(() => window.__roastProbe.start());
  for (let move = 0; move < config.moves; move += 1) {
    await page.keyboard.press("ArrowDown");
  }
  const frameGaps = await page.evaluate(() => window.__roastProbe.stop());
  await page.waitForTimeout(280);
  const data = await page.evaluate((beforeTimingCount) => {
    const api = window.__ROAST__;
    const snapshot = api.snapshot();
    const timings = snapshot.timings.slice(beforeTimingCount).map((timing) => ({
      seq: timing.seq,
      toIndex: timing.toIndex,
      batchId: timing.batchId,
      stableMs: timing.accessibleToStableMs,
      frameMs: timing.accessibleToFrameMs,
      mismatch: timing.mismatch,
    }));
    const activeElement = document.activeElement;
    const activeRow = activeElement?.closest?.(".roast-row") ?? null;
    const visibleRows = api.getVisibleRows().filter((row) => row.inViewport);
    return {
      activeIndex: snapshot.activeIndex,
      activeBatchId: snapshot.activeBatchId,
      activeRowId: activeRow?.dataset.batchId ?? null,
      activeTabIndex: activeRow?.tabIndex ?? null,
      renderedRowCount: snapshot.renderedRowCount,
      scrollTop: snapshot.scrollTop,
      visibleIds: visibleRows.map((row) => row.batchId),
      timings,
      focusEventCount: window.__roastProbe.focusEvents.length,
      focusIds: window.__roastProbe.focusEvents.map((event) => event.id),
    };
  }, beforeCount);
  await context.close();

  const frameLatencies = data.timings.map((timing) => timing.frameMs).filter((value) => Number.isFinite(value) && value > 0);
  const stableLatencies = data.timings.map((timing) => timing.stableMs);
  const mismatchCount = data.timings.filter((timing) => timing.mismatch).length;
  const over32Frames = frameGaps.filter((gap) => gap > 32).length;
  const result = {
    ...config,
    pageErrors,
    samples: data.timings.length,
    renderedRowCount: data.renderedRowCount,
    finalActiveIndex: data.activeIndex,
    finalActiveBatchId: data.activeBatchId,
    activeRowId: data.activeRowId,
    activeTabIndex: data.activeTabIndex,
    finalVisible: data.visibleIds.includes(data.activeBatchId),
    focusEventCount: data.focusEventCount,
    mismatchCount,
    latencyFrameP95Ms: rounded(percentile(frameLatencies, 0.95)),
    latencyFrameMaxMs: rounded(Math.max(0, ...frameLatencies)),
    latencyStableP95Ms: rounded(percentile(stableLatencies, 0.95)),
    latencyStableMaxMs: rounded(Math.max(0, ...stableLatencies)),
    frameGapP95Ms: rounded(percentile(frameGaps, 0.95)),
    frameGapMaxMs: rounded(Math.max(0, ...frameGaps)),
    framesOver32: over32Frames,
    framesOver32PerHundredRows: rounded(over32Frames / (config.moves / 100), 3),
  };

  const latencyLimit = config.viewport === "desktop" ? 90 : 160;
  check(result.pageErrors.length === 0, `${config.viewport}/${config.profile} 无页面错误`, result.pageErrors);
  check(result.samples === config.moves, `${config.viewport}/${config.profile} 采集到 ${config.moves} 次导航`, { samples: result.samples });
  check(mismatchCount === 0, `${config.viewport}/${config.profile} 可访问行与可见行不一致次数为 0`, result);
  check(result.finalActiveBatchId === result.activeRowId, `${config.viewport}/${config.profile} 最终焦点行与活动批次一致`, result);
  check(result.finalVisible, `${config.viewport}/${config.profile} 最终活动行在视口内`, result);
  check(result.activeTabIndex === 0, `${config.viewport}/${config.profile} 活动行 roving tabindex=0`, result);
  check(result.latencyFrameP95Ms <= latencyLimit, `${config.viewport}/${config.profile} 播报-稳定 p95 ≤ ${latencyLimit}ms`, result);
  check(result.latencyFrameMaxMs <= 400, `${config.viewport}/${config.profile} 播报-稳定 max ≤ 400ms`, result);
  if (config.frameCheck) {
    check(result.frameGapP95Ms <= 20, `${config.viewport}/${config.profile} 帧间隔 p95 ≤ 20ms`, result);
    check(result.framesOver32PerHundredRows <= 4, `${config.viewport}/${config.profile} 每百行 >32ms 帧 ≤ 4`, result);
  }
  return result;
}

function readProc(path) {
  try {
    return readFileSync(path, "utf8");
  } catch {
    return "";
  }
}

function findBrowserRoot(profileDir) {
  for (const entry of readdirSync("/proc")) {
    if (!/^\d+$/.test(entry)) continue;
    const command = readProc(`/proc/${entry}/cmdline`);
    if (command.includes(profileDir) && command.includes("chrome") && !command.includes("--type=")) {
      return Number(entry);
    }
  }
  return null;
}

function processChildren(pid) {
  const children = readProc(`/proc/${pid}/task/${pid}/children`).trim();
  return children ? children.split(/\s+/).map(Number) : [];
}

function processTree(pid, output = []) {
  output.push(pid);
  for (const child of processChildren(pid)) processTree(child, output);
  return output;
}

function rendererRssMiB(root) {
  return Math.max(
    0,
    ...processTree(root)
      .filter((pid) => readProc(`/proc/${pid}/cmdline`).includes("--type=renderer"))
      .map((pid) => {
        const match = readProc(`/proc/${pid}/status`).match(/^VmRSS:\s+(\d+) kB/m);
        return match ? Number(match[1]) / 1024 : 0;
      }),
  );
}

async function measureMemory(profile) {
  const profileDir = `/tmp/roast-accept-mem-${process.pid}-${profile}-${Date.now()}`;
  const context = await chromium.launchPersistentContext(profileDir, {
    headless: true,
    executablePath: existsSync(chromePath) ? chromePath : undefined,
    args: [
      "--no-proxy-server",
      "--force-renderer-accessibility",
      "--disable-background-timer-throttling",
      "--disable-gpu",
      "--disable-software-rasterizer",
      "--disable-crash-reporter",
      "--disable-breakpad",
      "--disable-background-networking",
      "--disable-sync",
      "--disable-default-apps",
      "--disable-extensions",
      "--disable-component-extensions-with-background-pages",
      "--no-first-run",
    ],
    env: browserEnv(),
    viewport: { width: 1024, height: 768, hasTouch: true },
  });
  await new Promise((resolvePromise) => setTimeout(resolvePromise, 250));
  const root = findBrowserRoot(profileDir);
  check(root !== null, `memory/${profile} 找到 Chromium 进程根`, { profileDir });
  let peakRss = 0;
  const timer = setInterval(() => {
    if (root) peakRss = Math.max(peakRss, rendererRssMiB(root));
  }, 25);
  const page = context.pages()[0] ?? (await context.newPage());
  const errors = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  await page.goto(`${baseUrl}/?sample=${profile}`, { waitUntil: "domcontentloaded" });
  await waitReady(page);
  await page.waitForTimeout(200);
  await page.evaluate((start) => window.__ROAST__.navigate(start, { focus: true, placement: "center" }), profile === "triple" ? 6000 : 1500);
  for (let move = 0; move < 120; move += 1) await page.keyboard.press("ArrowDown");
  await page.waitForTimeout(350);
  if (root) peakRss = Math.max(peakRss, rendererRssMiB(root));
  const jsHeapBytes = await page.evaluate(() => performance.memory?.usedJSHeapSize ?? 0);
  const highWatermarkMiB = root
    ? rounded(
        Math.max(
          0,
          ...processTree(root)
            .filter((pid) => readProc(`/proc/${pid}/cmdline`).includes("--type=renderer"))
            .map((pid) => {
              const match = readProc(`/proc/${pid}/status`).match(/^VmHWM:\s+(\d+) kB/m);
              return match ? Number(match[1]) / 1024 : 0;
            }),
        ),
        1,
      )
    : 0;
  clearInterval(timer);
  await context.close();
  rmSync(profileDir, { recursive: true, force: true });
  const result = {
    profile,
    peakRendererRssMiB: rounded(peakRss, 1),
    rendererVmHwmMiB: highWatermarkMiB,
    jsHeapMiB: rounded(jsHeapBytes / 1024 / 1024, 1),
    pageErrors: errors,
    limitMiB: 320,
  };
  const peakForLimit = Math.max(result.peakRendererRssMiB, result.rendererVmHwmMiB);
  check(errors.length === 0, `memory/${profile} 无页面错误`, errors);
  check(peakForLimit <= 320, `memory/${profile} 峰值渲染进程 RSS/HWM ≤ 320 MiB`, result);
  return result;
}

async function measurePersistence(browser) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  await page.goto(`${baseUrl}/?sample=base`, { waitUntil: "domcontentloaded" });
  await waitReady(page);
  await page.evaluate(() => window.localStorage.clear());
  await page.reload({ waitUntil: "domcontentloaded" });
  await waitReady(page);
  for (let move = 0; move < 12; move += 1) await page.keyboard.press("ArrowDown");
  await page.selectOption(".roast-row.is-active .status-select", "approved");
  for (let move = 0; move < 3; move += 1) await page.keyboard.press("ArrowDown");
  await page.evaluate(() => window.__ROAST__.flush());
  const before = await page.evaluate(() => {
    const ledger = window.__ROAST__.getLedger();
    const entry = Object.values(ledger.entries)[0];
    return { cursorBatchId: ledger.cursorBatchId, cursorViewIndex: ledger.cursorViewIndex, entry };
  });
  await page.reload({ waitUntil: "domcontentloaded" });
  await waitReady(page);
  await page.waitForTimeout(300);
  const afterReload = await page.evaluate(() => ({
    activeBatchId: window.__ROAST__.snapshot().activeBatchId,
    ledger: window.__ROAST__.getLedger(),
  }));
  await page.goto(`${baseUrl}/?sample=triple`, { waitUntil: "domcontentloaded" });
  await waitReady(page);
  await page.waitForTimeout(200);
  const tripleLookup = await page.evaluate((batchId) => {
    const ledger = window.__ROAST__.getLedger();
    return { exists: Boolean(ledger.entries[batchId]), entry: ledger.entries[batchId] ?? null };
  }, before.entry.batchId);
  await context.close();

  const result = { before, afterReload: { activeBatchId: afterReload.activeBatchId, cursorBatchId: afterReload.ledger.cursorBatchId }, tripleLookup };
  check(Boolean(before.entry?.batchId), "台账产生条目", result);
  check(before.entry?.beanName && before.entry.process && before.entry.status, "台账包含编号、豆种处理法与状态", before.entry);
  check(typeof before.entry?.handoffStartRow === "number", "台账包含交接起始行", before.entry);
  check(afterReload.activeBatchId === before.cursorBatchId, "重开同一样本后光标批次一致", result);
  check(afterReload.ledger.cursorBatchId === before.cursorBatchId, "重开后台账交接批次一致", result);
  check(afterReload.ledger.entries[before.entry.batchId]?.status === "approved", "重开后核对结论保留", result);
  check(tripleLookup.exists && tripleLookup.entry.batchId === before.entry.batchId, "三倍行数下台账按稳定批次 ID 回指，不错配", result);
  return result;
}

const server = startServer();
let browser;
try {
  await waitForServer();
  await mkdir(resolve(root, "artifacts"), { recursive: true });
  browser = await chromium.launch({
    headless: true,
    executablePath: existsSync(chromePath) ? chromePath : undefined,
    args: ["--no-proxy-server", "--force-renderer-accessibility", "--disable-background-timer-throttling", "--disable-renderer-backgrounding"],
    env: browserEnv(),
  });

  const firstScreen = [];
  for (const viewportName of Object.keys(viewports)) {
    for (const profile of ["empty", "single", "base", "triple"]) {
      for (const networkName of ["normal", "shared"]) {
        const item = await measureFirstScreen(browser, viewportName, profile, networkName);
        firstScreen.push(item);
        check(item.readyMs <= 2500, `首屏可交互 ≤ 2.5s：${viewportName}/${profile}/${networkName}`, item);
        check(item.cls <= 0.05, `首屏 CLS ≤ 0.05：${viewportName}/${profile}/${networkName}`, item);
        check(item.headerVisible, `首屏表头可见：${viewportName}/${profile}/${networkName}`, item);
        check(item.sampleCount === ({ empty: 0, single: 1, base: 3000, triple: 9000 })[profile], `样本行数正确：${profile}`, item);
      }
    }
  }

  const navigation = [];
  for (const config of navigationCases) navigation.push(await runNavigationCase(browser, config));

  const persistence = await measurePersistence(browser);
  await browser.close();
  browser = null;

  const memory = [await measureMemory("base"), await measureMemory("triple")];

  const report = {
    generatedAt: new Date().toISOString(),
    thresholds: {
      desktopLatencyP95Ms: 90,
      tabletLatencyP95Ms: 160,
      latencyMaxMs: 400,
      tabletFrameGapP95Ms: 20,
      frameOver32PerHundredRowsMax: 4,
      firstInteractiveMs: 2500,
      clsMax: 0.05,
      memoryRssMiB: 320,
    },
    firstScreen,
    navigation,
    memory,
    persistence,
    failures,
    pass: failures.length === 0,
  };
  await writeFile(resolve(root, "artifacts", "acceptance-report.json"), `${JSON.stringify(report, null, 2)}\n`, "utf8");
  console.table(firstScreen.filter((item) => item.network === "shared").map((item) => ({
    viewport: item.viewport, profile: item.profile, readyMs: Math.round(item.readyMs), cls: item.cls.toFixed(4), bytesKiB: Math.round(item.bytes / 1024), domRows: item.domRows,
  })));
  console.table(navigation.map((item) => ({
    viewport: item.viewport, profile: item.profile, start: item.start, moves: item.samples,
    latP95: item.latencyFrameP95Ms, max: item.latencyFrameMaxMs, mismatch: item.mismatchCount,
    frameP95: item.frameGapP95Ms, over32: item.framesOver32, per100: item.framesOver32PerHundredRows,
  })));
  console.table(memory.map((item) => ({ profile: item.profile, peakRssMiB: item.peakRendererRssMiB, jsHeapMiB: item.jsHeapMiB, limit: item.limitMiB })));
  console.log(`Persistence cursor: ${persistence.before.cursorBatchId} -> ${persistence.afterReload.activeBatchId}; triple entry=${persistence.tripleLookup.exists}`);
  if (report.pass) console.log("ACCEPTANCE PASSED: artifacts/acceptance-report.json");
  else {
    console.error(`ACCEPTANCE FAILED: ${failures.length} failure(s); see artifacts/acceptance-report.json`);
    process.exitCode = 1;
  }
} finally {
  await browser?.close().catch(() => undefined);
  server.kill("SIGTERM");
}
