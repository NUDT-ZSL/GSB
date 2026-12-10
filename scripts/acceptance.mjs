import { execSync, spawn } from 'node:child_process';
import {
  appendFileSync,
  existsSync,
  mkdirSync,
  readFileSync,
  writeFileSync,
} from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const ART = join(ROOT, 'artifacts', 'acceptance');
mkdirSync(ART, { recursive: true });
mkdirSync(join(ART, 'font-cache'), { recursive: true });

const SMOKE = process.env.ACCEPTANCE_SMOKE === '1' || process.env.npm_lifecycle_event === 'smoke';
const LOADS = Number(process.env.ACCEPTANCE_LOADS ?? (SMOKE ? 2 : 24));
const OPENS = Number(process.env.ACCEPTANCE_OPENS ?? (SMOKE ? 4 : 6));
const FIELD_ALL = process.env.ACCEPTANCE_FIELD_ALL !== '0' && !SMOKE;
const DATASET_IDS = (process.env.ACCEPTANCE_DATASETS ?? (SMOKE ? 'base' : 'base,triple'))
  .split(',').map((value) => value.trim()).filter(Boolean);
const FIELD_DATASET_IDS = (process.env.ACCEPTANCE_FIELD_DATASETS ?? (FIELD_ALL ? 'base,triple' : 'base'))
  .split(',').map((value) => value.trim()).filter(Boolean);

const LIMITS = {
  normalOpenP95Ms: 400,
  restrictedOpenP95Ms: 1200,
  openMaxMs: 2500,
  firstFrameRatioMin: 0.6,
  firstScreenBytes: 900 * 1024,
  unpresentedRatioMax: 0.25,
  restrictedListP95Ms: 3000,
  longTaskMaxMs: 150,
  frameIntervalP95Ms: 50,
  openScaleGrowthMax: 1.6,
  readyScaleGrowthMax: 1.5,
  rendererMemoryMiB: 512,
};

const VIEWPORTS = {
  tablet: { width: 768, height: 1024, deviceScaleFactor: 2, hasTouch: true, label: '平板 768×1024' },
  desktop: { width: 1440, height: 900, deviceScaleFactor: 1, hasTouch: false, label: '桌面 1440×900' },
};

const NETWORKS = {
  normal: { id: 'normal', label: '常规网络', throttle: null },
  restricted: {
    id: 'restricted',
    label: '受限网络',
    throttle: { latency: 200, downloadThroughput: 100 * 1024, uploadThroughput: 100 * 1024 },
  },
};

const checks = [];
const networkLedger = [];
const startedAt = new Date().toISOString();

function readJson(relativePath) {
  return JSON.parse(readFileSync(join(ROOT, relativePath), 'utf8'));
}

function check(name, pass, detail = '') {
  const record = { name, pass: Boolean(pass), detail: String(detail).slice(0, 2400) };
  checks.push(record);
  console.log(`${pass ? '✓' : '✗'} ${name}${detail ? ` — ${String(detail).slice(0, 220)}` : ''}`);
  return record;
}

function percentile(values, p) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.ceil(sorted.length * p) - 1);
  return sorted[Math.max(0, index)];
}

function timingStats(values) {
  const numeric = values.map(Number).filter(Number.isFinite);
  if (numeric.length === 0) return { count: 0, medianMs: 0, p95Ms: 0, maxMs: 0, minMs: 0, meanMs: 0 };
  return {
    count: numeric.length,
    medianMs: Number(percentile(numeric, 0.5).toFixed(2)),
    p95Ms: Number(percentile(numeric, 0.95).toFixed(2)),
    maxMs: Number(Math.max(...numeric).toFixed(2)),
    minMs: Number(Math.min(...numeric).toFixed(2)),
    meanMs: Number((numeric.reduce((sum, value) => sum + value, 0) / numeric.length).toFixed(2)),
  };
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function findChromium() {
  if (process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE && existsSync(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE)) {
    return process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;
  }
  const home = process.env.HOME ?? '/home/liang';
  const candidates = [
    '/home/liang/.feedback/runtime-home/a35962ed02dba59c4327e3d71a43439a816b0573acbeeeb1022f6fa6b6077547/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
    join(home, '.cache/ms-playwright/chromium-1255/chrome-linux64/chrome'),
    '/home/liang/.local/chrome-linux/chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/usr/bin/google-chrome',
  ];
  return candidates.find((candidate) => existsSync(candidate)) ?? chromium.executablePath();
}

function makeBrowserEnv() {
  const env = { ...process.env };
  const libDir = '/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu';
  if (existsSync(join(libDir, 'libnss3.so'))) {
    env.LD_LIBRARY_PATH = [libDir, env.LD_LIBRARY_PATH].filter(Boolean).join(':');
  }
  const fontConf = join(ART, 'fontconfig.conf');
  writeFileSync(fontConf, `<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <dir>${join(ROOT, 'runtime', 'fonts')}</dir>
  <dir>/usr/share/fonts</dir>
  <dir>/usr/local/share/fonts</dir>
  <dir>${join(process.env.HOME ?? '/home/liang', '.local', 'share', 'fonts')}</dir>
  <cachedir>${join(ART, 'font-cache')}</cachedir>
  <config></config>
</fontconfig>
`, 'utf8');
  env.FONTCONFIG_FILE = fontConf;
  return env;
}

function startServer() {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [join(ROOT, 'scripts', 'serve.mjs'), 'dist', '0'], {
      cwd: ROOT,
      stdio: ['ignore', 'pipe', 'pipe'],
      env: process.env,
    });
    let settled = false;
    const onData = (chunk) => {
      const text = chunk.toString();
      const match = text.match(/SERVE_READY (http:\/\/127\.0\.0\.1:\d+)\//);
      if (match && !settled) {
        settled = true;
        resolve({ child, baseUrl: match[1] });
      }
    };
    child.stdout.on('data', onData);
    child.stderr.on('data', () => {});
    child.on('error', reject);
    setTimeout(() => {
      if (!settled) reject(new Error('static server start timeout'));
    }, 15000);
  });
}

function installProbe() {
  window.__ACCEPT_PROBE__ = {
    longTasks: [],
    frames: [],
    elementPaints: [],
    marks: {},
  };
  try {
    const longObserver = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        window.__ACCEPT_PROBE__.longTasks.push({
          startTime: entry.startTime,
          duration: entry.duration,
          name: entry.name,
        });
      }
    });
    longObserver.observe({ entryTypes: ['longtask'] });
  } catch {
    // Long Task API is optional.
  }
  try {
    const elementObserver = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        const elementEntry = entry;
        window.__ACCEPT_PROBE__.elementPaints.push({
          key: elementEntry.element?.dataset?.openKey ?? null,
          renderTime: elementEntry.renderTime ?? 0,
          startTime: entry.startTime,
        });
      }
    });
    elementObserver.observe({ type: 'element', buffered: true });
  } catch {
    // Element Timing is optional.
  }
  let lastFrame = performance.now();
  function frameLoop(now) {
    window.__ACCEPT_PROBE__.frames.push({ t: now, d: now - lastFrame });
    lastFrame = now;
    requestAnimationFrame(frameLoop);
  }
  requestAnimationFrame(frameLoop);
}

function roleForUrl(name) {
  let pathname = name;
  try {
    pathname = new URL(name).pathname;
  } catch {
    // Keep raw name for classification.
  }
  if (pathname === '/' || pathname.endsWith('/index.html')) return 'document';
  if (pathname.endsWith('/assets/app.js')) return 'app-script';
  if (pathname.endsWith('/assets/styles.css')) return 'stylesheet';
  if (pathname.endsWith('/data/ledger/base/index.json') || pathname.endsWith('/data/ledger/triple/index.json')) {
    return 'catalog-index';
  }
  if (pathname.includes('/details/')) return 'detail-resource';
  if (pathname.includes('/photos/')) return 'photo-resource';
  if (pathname.endsWith('/build-info.json')) return 'build-info';
  return 'other';
}

async function createSession(browser, dataset, networkKey, viewportKey, scenario) {
  const viewport = VIEWPORTS[viewportKey];
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    deviceScaleFactor: viewport.deviceScaleFactor,
    hasTouch: viewport.hasTouch,
  });
  await context.addInitScript(installProbe);
  const page = await context.newPage();
  const consoleErrors = [];
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text().slice(0, 800));
  });
  page.on('pageerror', (error) => consoleErrors.push(String(error).slice(0, 800)));
  const cdp = await context.newCDPSession(page);
  await cdp.send('Network.enable');
  const network = NETWORKS[networkKey];
  if (network.throttle) {
    await cdp.send('Network.emulateNetworkConditions', { offline: false, ...network.throttle });
  }
  return { context, page, cdp, consoleErrors, dataset, networkKey, viewportKey, scenario };
}

async function navigateWorkbench(session, baseUrl, dataset, scenario) {
  const url = `${baseUrl}/?dataset=${dataset}&scenario=${encodeURIComponent(scenario)}`;
  await session.page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await session.page.waitForFunction(() => window.__WORKBENCH__?.ready === true, null, { timeout: 20000 });
  return session.page.evaluate(() => ({ ...window.__WORKBENCH__.timing }));
}

async function captureResources(page) {
  return page.evaluate(() => {
    const navigation = performance.getEntriesByType('navigation')[0];
    const resources = performance.getEntriesByType('resource').map((entry) => ({
      name: entry.name,
      initiatorType: entry.initiatorType,
      startTime: entry.startTime,
      responseEnd: entry.responseEnd,
      transferSize: entry.transferSize || 0,
      encodedBodySize: entry.encodedBodySize || 0,
      decodedBodySize: entry.decodedBodySize || 0,
    }));
    const fcp = performance.getEntriesByName('first-contentful-paint')[0]?.startTime ?? null;
    return {
      fcpMs: fcp,
      navigation: {
        name: location.href,
        transferSize: navigation?.transferSize || 0,
        encodedBodySize: navigation?.encodedBodySize || 0,
        responseEnd: navigation?.responseEnd || 0,
      },
      resources,
    };
  });
}

function summarizeBytes(snapshot, readyAt) {
  const entries = [
    {
      name: snapshot.navigation.name,
      transferSize: snapshot.navigation.transferSize,
      responseEnd: snapshot.navigation.responseEnd,
      role: 'document',
      phase: 'first-screen',
    },
    ...snapshot.resources.map((resource) => ({
      name: resource.name,
      transferSize: resource.transferSize,
      responseEnd: resource.responseEnd,
      role: roleForUrl(resource.name),
      phase: typeof readyAt === 'number' && resource.responseEnd > readyAt + 2 ? 'interaction' : 'first-screen',
    })),
  ];
  const totalBytes = entries.reduce((sum, entry) => sum + entry.transferSize, 0);
  const criticalRoles = new Set(['document', 'app-script', 'stylesheet', 'catalog-index']);
  const nonCriticalEntries = entries.filter((entry) => !criticalRoles.has(entry.role));
  const unpresentedBytes = nonCriticalEntries.reduce((sum, entry) => sum + entry.transferSize, 0);
  return {
    totalBytes,
    totalKiB: Number((totalBytes / 1024).toFixed(2)),
    unpresentedBytes,
    unpresentedRatio: totalBytes > 0 ? Number((unpresentedBytes / totalBytes).toFixed(4)) : 0,
    fcpMs: snapshot.fcpMs == null ? null : Number(snapshot.fcpMs.toFixed(2)),
    entries,
  };
}

async function clickComponent(page, key, options = {}) {
  if (!/^[A-Za-z0-9_-]+$/.test(key)) throw new Error(`Unsafe key in selector: ${key}`);
  const selector = `.component-row[data-key="${key}"]`;
  const attempts = options.attempts ?? 2;
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    try {
      await page.evaluate((targetKey) => {
        document.querySelector(`.component-row[data-key="${targetKey}"]`)?.scrollIntoView({ block: 'center' });
      }, key);
      await page.click(selector, { timeout: 10000 });
      await page.waitForFunction((targetKey) => {
        const sample = window.__WORKBENCH__?.lastOpen;
        return Boolean(sample && sample.key === targetKey && sample.complete);
      }, key, { timeout: 8000 });
      break;
    } catch (error) {
      if (attempt === attempts) throw error;
      await sleep(400 * attempt);
    }
  }
  const sample = await page.evaluate((targetKey) => {
    const samples = window.__WORKBENCH__.openSamples.filter((item) => item.key === targetKey);
    return samples.at(-1);
  }, key);
  let photo = null;
  if (options.waitPhoto) {
    photo = await page.waitForFunction(() => {
      const image = document.querySelector('.detail-content img');
      return Boolean(image && image.complete && image.naturalWidth > 0);
    }, null, { timeout: 4000 }).then(() => page.evaluate(() => {
      const image = document.querySelector('.detail-content img');
      return { naturalWidth: image?.naturalWidth ?? 0, naturalHeight: image?.naturalHeight ?? 0 };
    })).catch((error) => ({ error: String(error) }));
  }
  const paint = await page.evaluate((targetKey) => {
    const paints = window.__ACCEPT_PROBE__?.elementPaints.filter((item) => item.key === targetKey) ?? [];
    return paints.at(-1) ?? null;
  }, key);
  return { sample, photo, paint };
}

function normalizeOpenSample(result, meta) {
  const sample = result.sample;
  return {
    ...meta,
    key: sample.key,
    recordNo: sample.recordNo,
    componentId: sample.componentId,
    source: sample.source,
    latencyMs: Number(sample.latencyMs.toFixed(2)),
    clickToCommitMs: sample.commitAt && sample.clickAt ? Number((sample.commitAt - sample.clickAt).toFixed(2)) : null,
    firstFrameRatio: Number(sample.firstFrameRatio.toFixed(4)),
    elementPaintRatio: result.paint?.renderTime
      ? Number(((result.paint.renderTime - sample.clickAt) / Math.max(0.1, sample.latencyMs)).toFixed(4))
      : null,
    paintAt: sample.paintAt || result.paint?.renderTime || 0,
    complete: sample.complete,
    error: sample.error ?? null,
    photo: result.photo ?? null,
  };
}

function chooseKeys(allKeys, count, loadIndex) {
  if (allKeys.length <= count) return [...allKeys];
  const picked = [];
  const seen = new Set();
  for (let index = 0; index < count; index += 1) {
    const position = Math.floor(((index + 0.5 + (loadIndex % 3) * 0.17) / count) * allKeys.length) % allKeys.length;
    let key = allKeys[position];
    let guard = 0;
    while (seen.has(key) && guard < allKeys.length) {
      key = allKeys[(position + guard) % allKeys.length];
      guard += 1;
    }
    seen.add(key);
    picked.push(key);
  }
  return picked;
}

async function runInteractionStress(session, keys) {
  const { page } = session;
  const cycleKeys = keys.slice(0, Math.min(12, keys.length));
  const listBefore = await page.evaluate(() => {
    const pane = document.querySelector('.list-pane')?.getBoundingClientRect();
    const scrollRegion = document.querySelector('#list-scroll')?.getBoundingClientRect();
    return {
      countText: document.querySelector('#result-count')?.textContent?.trim() ?? null,
      rowCount: document.querySelectorAll('.component-row').length,
      apiCount: window.__WORKBENCH__.getFilteredKeys().length,
      pane: pane ? { x: pane.x, y: pane.y, width: pane.width, height: pane.height } : null,
      scroll: scrollRegion ? { x: scrollRegion.x, y: scrollRegion.y, width: scrollRegion.width, height: scrollRegion.height } : null,
      scrollTop: document.querySelector('#list-scroll')?.scrollTop ?? 0,
    };
  });
  await page.evaluate(() => {
    window.__ACCEPT_PROBE__.marks.stressStart = performance.now();
  });
  const cycles = 30;
  for (let cycle = 0; cycle < cycles; cycle += 1) {
    const key = cycleKeys[cycle % cycleKeys.length];
    await clickComponent(page, key);
    await page.click('#detail-close', { timeout: 3000 });
    await page.waitForFunction(() => document.querySelector('#detail-title')?.textContent === '选择一条构件', null, { timeout: 3000 });
  }
  await page.evaluate(() => {
    window.__ACCEPT_PROBE__.marks.stressEnd = performance.now();
  });
  const listAfter = await page.evaluate(() => {
    const pane = document.querySelector('.list-pane')?.getBoundingClientRect();
    const scrollRegion = document.querySelector('#list-scroll')?.getBoundingClientRect();
    return {
      countText: document.querySelector('#result-count')?.textContent?.trim() ?? null,
      rowCount: document.querySelectorAll('.component-row').length,
      apiCount: window.__WORKBENCH__.getFilteredKeys().length,
      pane: pane ? { x: pane.x, y: pane.y, width: pane.width, height: pane.height } : null,
      scroll: scrollRegion ? { x: scrollRegion.x, y: scrollRegion.y, width: scrollRegion.width, height: scrollRegion.height } : null,
      scrollTop: document.querySelector('#list-scroll')?.scrollTop ?? 0,
    };
  });
  const layoutStable = Boolean(listBefore.pane && listAfter.pane && listBefore.scroll && listAfter.scroll) &&
    Math.abs(listBefore.pane.width - listAfter.pane.width) < 1 &&
    Math.abs(listBefore.pane.x - listAfter.pane.x) < 1 &&
    Math.abs(listBefore.pane.y - listAfter.pane.y) < 1 &&
    Math.abs(listBefore.scroll.width - listAfter.scroll.width) < 1 &&
    Math.abs(listBefore.scroll.x - listAfter.scroll.x) < 1 &&
    Math.abs(listBefore.scroll.y - listAfter.scroll.y) < 1 &&
    Math.abs(listBefore.scroll.height - listAfter.scroll.height) < 1;
  const listConsistency = {
    consistent: listBefore.rowCount === listAfter.rowCount &&
      listBefore.countText === listAfter.countText &&
      listAfter.rowCount === listAfter.apiCount &&
      Number(listAfter.countText) === listAfter.apiCount &&
      layoutStable,
    before: listBefore,
    after: listAfter,
    layoutStable,
  };
  const probe = await page.evaluate(() => ({
    longTasks: window.__ACCEPT_PROBE__.longTasks,
    frames: window.__ACCEPT_PROBE__.frames,
    marks: window.__ACCEPT_PROBE__.marks,
  }));
  const start = probe.marks.stressStart;
  const end = probe.marks.stressEnd;
  const stressLongTasks = probe.longTasks.filter((task) => task.startTime >= start - 16 && task.startTime <= end + 100);
  const frameDeltas = probe.frames
    .filter((frame) => frame.t >= start && frame.t <= end + 100)
    .map((frame) => frame.d)
    .filter((delta) => delta > 0 && delta < 1000);
  return {
    cycles,
    longTaskCount: stressLongTasks.length,
    longTaskMaxMs: Number(Math.max(0, ...stressLongTasks.map((task) => task.duration)).toFixed(2)),
    longTasksOver150: stressLongTasks.filter((task) => task.duration > LIMITS.longTaskMaxMs).length,
    frameCount: frameDeltas.length,
    frameIntervalP95Ms: percentile(frameDeltas, 0.95),
    frameIntervalMaxMs: Number(Math.max(0, ...frameDeltas).toFixed(2)),
    listConsistency,
  };
}

async function runMatrixCell(browser, baseUrl, dataset, networkKey, viewportKey) {
  const index = readJson(`data/ledger/${dataset}/index.json`);
  const allKeys = index.items.map((item) => item.k);
  const cell = {
    dataset,
    network: networkKey,
    viewport: viewportKey,
    profile: { network: NETWORKS[networkKey], viewport: VIEWPORTS[viewportKey] },
    loadCount: LOADS,
    opensPerLoad: OPENS,
    listReadyMs: [],
    fcpMs: [],
    byteSummaries: [],
    openSamples: [],
    firstOpenSamples: [],
    interaction: null,
    screenshots: [],
    consoleErrors: [],
    loadErrors: [],
  };

  for (let load = 0; load < LOADS; load += 1) {
    const session = await createSession(browser, dataset, networkKey, viewportKey, `${dataset}-${networkKey}-${viewportKey}-load${load}`);
    try {
      const timing = await navigateWorkbench(session, baseUrl, dataset, cell.scenario ?? 'matrix');
      cell.listReadyMs.push(timing.readyAt ?? 0);
      const firstSnapshot = await captureResources(session.page);
      const firstBytes = summarizeBytes(firstSnapshot, timing.readyAt);
      cell.fcpMs.push(firstBytes.fcpMs ?? 0);
      cell.byteSummaries.push(firstBytes);
      for (const entry of firstBytes.entries) {
        networkLedger.push({
          dataset, network: networkKey, viewport: viewportKey, load, phase: 'first-screen',
          role: entry.role, name: entry.name, bytes: entry.transferSize,
        });
      }

      const keys = chooseKeys(allKeys, OPENS, load);
      for (let openIndex = 0; openIndex < keys.length; openIndex += 1) {
        const result = await clickComponent(session.page, keys[openIndex], { waitPhoto: openIndex === 0 });
        const normalized = normalizeOpenSample(result, { load, openIndex });
        cell.openSamples.push(normalized);
        if (openIndex === 0) cell.firstOpenSamples.push(normalized);
      }

      if (load === 0) {
        cell.interaction = await runInteractionStress(session, allKeys);
        const shotPath = join(ART, `workbench-${dataset}-${networkKey}-${viewportKey}.png`);
        await clickComponent(session.page, allKeys[0]);
        await session.page.screenshot({ path: shotPath, fullPage: false });
        cell.screenshots.push(shotPath);
      }
      cell.consoleErrors.push(...session.consoleErrors);
      const allSnapshot = await captureResources(session.page);
      const allBytes = summarizeBytes(allSnapshot, timing.readyAt);
      for (const entry of allBytes.entries) {
        if (entry.phase === 'interaction') {
          networkLedger.push({
            dataset, network: networkKey, viewport: viewportKey, load, phase: 'interaction',
            role: entry.role, name: entry.name, bytes: entry.transferSize,
          });
        }
      }
    } catch (error) {
      cell.loadErrors.push({ load, error: error instanceof Error ? error.message : String(error) });
      console.error(`[matrix error] ${dataset}/${networkKey}/${viewportKey}/load${load}:`, error);
    } finally {
      await session.context.close().catch(() => {});
    }
  }

  cell.listReadyStats = timingStats(cell.listReadyMs);
  cell.fcpStats = timingStats(cell.fcpMs);
  cell.openStats = timingStats(cell.openSamples.map((sample) => sample.latencyMs));
  cell.firstOpenStats = timingStats(cell.firstOpenSamples.map((sample) => sample.latencyMs));
  cell.byteStats = {
    totalBytesMax: Math.max(0, ...cell.byteSummaries.map((item) => item.totalBytes)),
    totalKiBMax: Number((Math.max(0, ...cell.byteSummaries.map((item) => item.totalBytes)) / 1024).toFixed(2)),
    unpresentedRatioMax: Math.max(0, ...cell.byteSummaries.map((item) => item.unpresentedRatio)),
    unpresentedBytesMax: Math.max(0, ...cell.byteSummaries.map((item) => item.unpresentedBytes)),
  };
  cell.ratioMin = Math.min(1, ...cell.openSamples.map((sample) => sample.firstFrameRatio));
  cell.maxLatency = Math.max(0, ...cell.openSamples.map((sample) => sample.latencyMs));
  cell.failures = [];
  return cell;
}

function evaluateMatrixCell(cell) {
  const networkLimit = cell.network === 'restricted' ? LIMITS.restrictedOpenP95Ms : LIMITS.normalOpenP95Ms;
  const label = `${cell.dataset}/${cell.network}/${cell.viewport}`;
  check(`[R1] ${label} 首次展开 p95≤${networkLimit}ms`, cell.openStats.p95Ms <= networkLimit && cell.openSamples.length > 0,
    `p95=${cell.openStats.p95Ms} firstP95=${cell.firstOpenStats.p95Ms} max=${cell.maxLatency} n=${cell.openSamples.length}`);
  check(`[R1] ${label} 展开最大时延≤2500ms`, cell.maxLatency <= LIMITS.openMaxMs, `max=${cell.maxLatency}ms`);
  check(`[R1] ${label} 完整内容首帧比例≥60%`, cell.ratioMin >= LIMITS.firstFrameRatioMin, `minRatio=${cell.ratioMin}`);
  check(`[R2] ${label} 首屏实际下载≤900KiB`, cell.byteStats.totalBytesMax <= LIMITS.firstScreenBytes,
    `max=${cell.byteStats.totalKiBMax} KiB`);
  check(`[R2] ${label} 首屏未呈现资源占比≤25%`, cell.byteStats.unpresentedRatioMax <= LIMITS.unpresentedRatioMax,
    `ratio=${cell.byteStats.unpresentedRatioMax} bytes=${cell.byteStats.unpresentedBytesMax}`);
  if (cell.network === 'restricted') {
    check(`[R3] ${label} 受限网络列表可筛选 p95≤3000ms`, cell.listReadyStats.p95Ms <= LIMITS.restrictedListP95Ms,
      `p95=${cell.listReadyStats.p95Ms} max=${cell.listReadyStats.maxMs}`);
  }
  if (cell.interaction) {
    check(`[R4] ${label} 连续展开最长任务≤150ms`, cell.interaction.longTaskMaxMs <= LIMITS.longTaskMaxMs && cell.interaction.longTasksOver150 === 0,
      `maxLongTask=${cell.interaction.longTaskMaxMs}ms over=${cell.interaction.longTasksOver150}`);
    check(`[R4] ${label} 交互帧间隔 p95≤50ms`, cell.interaction.frameIntervalP95Ms <= LIMITS.frameIntervalP95Ms,
      `p95=${cell.interaction.frameIntervalP95Ms} max=${cell.interaction.frameIntervalMaxMs} frames=${cell.interaction.frameCount}`);
    check(`[R7] ${label} 展开/收起后列表数量与位置稳定`, cell.interaction.listConsistency.consistent,
      `before=${cell.interaction.listConsistency.before.rowCount}/${cell.interaction.listConsistency.before.countText} after=${cell.interaction.listConsistency.after.rowCount}/${cell.interaction.listConsistency.after.countText} layoutStable=${cell.interaction.listConsistency.layoutStable}`);
  }
  check(`[R8] ${label} 无页面错误且场景完成`, cell.loadErrors.length === 0 && cell.consoleErrors.length === 0 && cell.openSamples.length >= LOADS * OPENS * 0.8,
    `loadErrors=${cell.loadErrors.length} consoleErrors=${cell.consoleErrors.length} opens=${cell.openSamples.length}`);
}

async function runBoundaryChecks(browser, baseUrl) {
  const manifest = readJson('data/ledger/base/manifest.json');
  const edges = manifest.edges;
  const report = { loads: LOADS, samples: [], byteSummaries: [], empty: null, single: null, duplicates: [], errors: [] };
  for (let load = 0; load < Math.min(LOADS, 3); load += 1) {
    const session = await createSession(browser, 'base', 'restricted', 'tablet', `boundary-${load}`);
    try {
      const timing = await navigateWorkbench(session, baseUrl, 'base', `boundary-${load}`);
      const bytes = summarizeBytes(await captureResources(session.page), timing.readyAt);
      report.byteSummaries.push(bytes);

      await session.page.fill('#search-input', edges.emptyQuery);
      await session.page.waitForSelector('#empty-state:not([hidden])', { timeout: 5000 });
      const emptyCount = await session.page.locator('#result-count').textContent();
      const emptyRows = await session.page.locator('.component-row').count();
      report.empty = { query: edges.emptyQuery, countText: emptyCount?.trim(), rows: emptyRows };
      await session.page.click('#reset-filters');
      await session.page.waitForFunction(() => document.querySelector('#result-count')?.textContent !== '0', null, { timeout: 3000 });

      await session.page.fill('#search-input', edges.single.locationCode);
      await session.page.waitForFunction((code) => {
        const rows = document.querySelectorAll('.component-row');
        return rows.length === 1 && rows[0]?.dataset.key === code;
      }, edges.single.key, { timeout: 5000 });
      const singleResult = await clickComponent(session.page, edges.single.key, { waitPhoto: true });
      const singleDom = await readDetailDom(session.page, edges.single.key);
      const singleExpected = readJson(`data/ledger/base/details/${edges.single.key}.json`);
      report.single = {
        key: edges.single.key,
        sample: normalizeOpenSample(singleResult, { boundary: 'single', load }),
        matches: compareDetailDom(singleDom, singleExpected),
        dom: singleDom,
      };
      report.samples.push(report.single.sample);
      await session.page.click('#detail-close');

      await session.page.fill('#search-input', edges.duplicateGroups[0].componentId);
      await session.page.waitForFunction((expectedCount) => document.querySelectorAll('.component-row').length === expectedCount,
        edges.duplicateGroups[0].keys.length, { timeout: 5000 });
      for (const key of edges.duplicateGroups[0].keys) {
        const result = await clickComponent(session.page, key, { waitPhoto: true });
        const dom = await readDetailDom(session.page, key);
        const expected = readJson(`data/ledger/base/details/${key}.json`);
        const comparison = compareDetailDom(dom, expected);
        const entry = {
          key,
          componentId: expected.componentId,
          expectedConclusion: expected.inspection.conclusionLabel,
          actualConclusion: dom.conclusion,
          matches: comparison.matches,
          mismatches: comparison.mismatches,
          sample: normalizeOpenSample(result, { boundary: 'duplicate', load }),
        };
        report.duplicates.push(entry);
        report.samples.push(entry.sample);
      }
      await session.page.fill('#search-input', '');
      await session.page.click('#reset-filters').catch(() => {});
    } catch (error) {
      report.errors.push({ load, error: error instanceof Error ? error.message : String(error) });
    } finally {
      await session.context.close().catch(() => {});
    }
  }
  return report;
}

async function readDetailDom(page, key) {
  return page.evaluate((targetKey) => {
    const root = document.querySelector(`.detail-content[data-open-key="${targetKey}"]`);
    const text = (selector) => root?.querySelector(selector)?.textContent?.replace(/\s+/g, ' ').trim() ?? null;
    const image = root?.querySelector('img');
    return {
      componentId: text('[data-field="componentId"]'),
      location: text('[data-field="location"]'),
      dimensions: text('[data-field="dimensions"]'),
      materialCategory: text('[data-field="materialCategory"]'),
      conclusion: text('[data-field="conclusion"]'),
      photoSize: text('[data-field="photoSize"]'),
      remark: text('[data-field="remark"]'),
      checkedAt: text('[data-field="checkedAt"]'),
      inspector: text('[data-field="inspector"]'),
      inspectionSummary: text('[data-field="inspectionSummary"]'),
      reuseRecommendation: text('[data-field="reuseRecommendation"]'),
      imageSrc: image?.getAttribute('src') ?? null,
      naturalWidth: image?.naturalWidth ?? 0,
      naturalHeight: image?.naturalHeight ?? 0,
      imageComplete: Boolean(image?.complete),
    };
  }, key);
}

function compareDetailDom(dom, record) {
  const expected = {
    componentId: record.componentId,
    location: record.locationLabel,
    dimensions: record.dimensions.text,
    materialCategory: record.materialCategory,
    conclusion: record.inspection.conclusionLabel,
    photoSize: `${record.photo.widthPx} × ${record.photo.heightPx} px`,
    remark: record.remark,
    checkedAt: record.inspection.checkedAt,
    inspector: record.inspection.inspector,
    inspectionSummary: record.inspection.summary,
    reuseRecommendation: `判定建议：${record.reuseRecommendation}`,
  };
  const mismatches = [];
  for (const [field, value] of Object.entries(expected)) {
    if (dom[field] !== value) mismatches.push({ field, expected: value, actual: dom[field] });
  }
  if (dom.naturalWidth !== record.photo.widthPx || dom.naturalHeight !== record.photo.heightPx) {
    mismatches.push({ field: 'photoNaturalSize', expected: `${record.photo.widthPx}x${record.photo.heightPx}`, actual: `${dom.naturalWidth}x${dom.naturalHeight}` });
  }
  return { matches: mismatches.length === 0, mismatches };
}

async function runFieldConsistency(browser, baseUrl, dataset) {
  const bundle = readJson(`data/ledger/${dataset}/ledger.json`);
  const manifest = readJson(`data/ledger/${dataset}/manifest.json`);
  let records = bundle.records;
  if (!FIELD_ALL) {
    const edgeKeys = [
      manifest.edges.single.key,
      ...manifest.edges.duplicateGroups.flatMap((group) => group.keys),
      manifest.edges.specialTextKey,
    ];
    const ordinary = records.filter((record) => !edgeKeys.includes(record.key)).filter((_, index) => index % 24 === 0);
    records = [...records.filter((record) => edgeKeys.includes(record.key)), ...ordinary];
  }
  const jsonlPath = join(ART, `field-checks-${dataset}.jsonl`);
  writeFileSync(jsonlPath, '', 'utf8');
  const session = await createSession(browser, dataset, 'normal', 'desktop', `fields-${dataset}`);
  const mismatches = [];
  const failures = [];
  let photoFailures = 0;
  let fieldCheckCount = 0;
  try {
    await navigateWorkbench(session, baseUrl, dataset, `fields-${dataset}`);
    for (const record of records) {
      try {
        await clickComponent(session.page, record.key);
        await session.page.waitForFunction((key) => {
          const image = document.querySelector(`.detail-content[data-open-key="${key}"] img`);
          return Boolean(image && image.complete && image.naturalWidth > 0);
        }, record.key, { timeout: 5000 }).catch(() => {});
        const dom = await readDetailDom(session.page, record.key);
        const comparison = compareDetailDom(dom, record);
        fieldCheckCount += 12;
        if (!comparison.matches) mismatches.push({ key: record.key, componentId: record.componentId, mismatches: comparison.mismatches });
        if (dom.naturalWidth !== record.photo.widthPx || dom.naturalHeight !== record.photo.heightPx) photoFailures += 1;
        appendFileSync(jsonlPath, `${JSON.stringify({ key: record.key, componentId: record.componentId, ok: comparison.matches, mismatches: comparison.mismatches, photo: { expected: [record.photo.widthPx, record.photo.heightPx], actual: [dom.naturalWidth, dom.naturalHeight] } })}\n`, 'utf8');
      } catch (error) {
        const failure = { key: record.key, componentId: record.componentId, error: error instanceof Error ? error.message : String(error) };
        failures.push(failure);
        appendFileSync(jsonlPath, `${JSON.stringify({ ...failure, ok: false })}\n`, 'utf8');
      }
    }
  } finally {
    await session.context.close().catch(() => {});
  }
  return { dataset, requested: records.length, totalLedger: bundle.count, fieldCheckCount, mismatchCount: mismatches.length, mismatches: mismatches.slice(0, 30), failureCount: failures.length, failures: failures.slice(0, 30), photoFailures, jsonlPath };
}

function collectProcessSample(browserPid) {
  let rows = [];
  try {
    const output = execSync('ps -eo pid=,ppid=,rss=,args=', { encoding: 'utf8', maxBuffer: 16 * 1024 * 1024 });
    rows = output.trim().split('\n').map((line) => {
      const match = line.trim().match(/^(\d+)\s+(\d+)\s+(\d+)\s+(.*)$/);
      return match ? { pid: Number(match[1]), ppid: Number(match[2]), rssKb: Number(match[3]), args: match[4] } : null;
    }).filter(Boolean);
  } catch {
    return { treePeakKb: 0, rendererPeakKb: 0, rows: [] };
  }
  const descendants = new Set([browserPid]);
  let changed = true;
  while (changed) {
    changed = false;
    for (const row of rows) {
      if (!descendants.has(row.pid) && descendants.has(row.ppid)) {
        descendants.add(row.pid);
        changed = true;
      }
    }
  }
  const treeKb = rows.filter((row) => descendants.has(row.pid)).reduce((sum, row) => sum + row.rssKb, 0);
  const rendererKb = Math.max(0, ...rows.filter((row) => descendants.has(row.pid) && row.args.includes('--type=renderer')).map((row) => row.rssKb));
  return { treeKb, rendererKb, rows: rows.filter((row) => descendants.has(row.pid)) };
}

function findBrowserMainPid(executablePath) {
  try {
    const output = execSync('ps -eo pid=,ppid=,args=', { encoding: 'utf8', maxBuffer: 16 * 1024 * 1024 });
    const rows = output.trim().split('\n').map((line) => {
      const match = line.trim().match(/^(\d+)\s+(\d+)\s+(.*)$/);
      return match ? { pid: Number(match[1]), ppid: Number(match[2]), args: match[3] } : null;
    }).filter(Boolean);
    const matches = rows.filter((row) =>
      row.args.startsWith(executablePath) &&
      row.args.includes('--headless') &&
      !row.args.includes('--type='));
    matches.sort((a, b) => b.pid - a.pid);
    return matches[0]?.pid ?? 0;
  } catch {
    return 0;
  }
}

async function runMemoryWorkload(browser, baseUrl, executablePath) {
  const browserPid = findBrowserMainPid(executablePath);
  console.log(`[memory] browser main pid=${browserPid}`);
  const samples = [];
  const timer = setInterval(() => samples.push(collectProcessSample(browserPid)), 120);
  const session = await createSession(browser, 'triple', 'normal', 'desktop', 'memory-triple');
  try {
    await navigateWorkbench(session, baseUrl, 'triple', 'memory-triple');
    const keys = readJson('data/ledger/triple/index.json').items.map((item) => item.k);
    for (const key of chooseKeys(keys, 24, 9)) {
      await clickComponent(session.page, key);
    }
    await runInteractionStress(session, keys);
    await sleep(2500);
  } finally {
    clearInterval(timer);
    samples.push(collectProcessSample(browserPid));
    await session.context.close().catch(() => {});
  }
  const treePeakKb = Math.max(0, ...samples.map((sample) => sample.treeKb));
  const rendererPeakKb = Math.max(0, ...samples.map((sample) => sample.rendererKb));
  const last = samples.at(-1)?.rows ?? [];
  const topProcesses = last.sort((a, b) => b.rssKb - a.rssKb).slice(0, 10).map((row) => ({
    pid: row.pid,
    role: row.args.includes('--type=renderer') ? 'renderer' : row.args.includes('--type=gpu-process') ? 'gpu' : row.args.includes('--type=utility') ? 'utility' : row.pid === browserPid ? 'browser-main' : 'other',
    rssMiB: Number((row.rssKb / 1024).toFixed(1)),
  }));
  return {
    sampleCount: samples.length,
    treePeakMiB: Number((treePeakKb / 1024).toFixed(1)),
    rendererPeakMiB: Number((rendererPeakKb / 1024).toFixed(1)),
    topProcesses,
  };
}

async function runConditionSwitch(browser, baseUrl) {
  const session = await createSession(browser, 'base', 'normal', 'desktop', 'condition-switch');
  try {
    await navigateWorkbench(session, baseUrl, 'base', 'condition-switch');
    const firstKey = readJson('data/ledger/base/index.json').items[0].k;
    const first = await clickComponent(session.page, firstKey);
    const cdp = await session.context.newCDPSession(session.page);
    await cdp.send('Network.enable');
    await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 200, downloadThroughput: 100 * 1024, uploadThroughput: 100 * 1024 });
    await session.page.setViewportSize({ width: 768, height: 1024 });
    await sleep(300);
    const nextKey = readJson('data/ledger/base/index.json').items[20].k;
    const switched = await clickComponent(session.page, nextKey);
    return {
      firstLatencyMs: first.sample.latencyMs,
      switchedLatencyMs: switched.sample.latencyMs,
      ratio: switched.sample.firstFrameRatio,
      viewport: { width: 768, height: 1024 },
      network: 'restricted-after-load',
      pass: switched.sample.latencyMs <= LIMITS.restrictedOpenP95Ms && switched.sample.firstFrameRatio >= LIMITS.firstFrameRatioMin,
    };
  } finally {
    await session.context.close().catch(() => {});
  }
}

function buildMarkdown(report) {
  const lines = [];
  lines.push('# 拆除构件检索工作台 · 真实浏览器验收报告');
  lines.push('');
  lines.push(`- 生成时间：${report.generatedAt}`);
  lines.push(`- 构建：${report.build.buildId}`);
  lines.push(`- 浏览器：${report.browser.name} ${report.browser.version}`);
  lines.push(`- Chromium：${report.browser.executablePath}`);
  lines.push(`- 采样配置：每格 ${report.config.loads} 次导航 × ${report.config.opens} 次展开`);
  lines.push('');
  lines.push('## 门禁结论');
  lines.push('');
  lines.push(`- 总体：${report.summary.pass ? '✅ PASS' : '❌ FAIL'}`);
  lines.push(`- 检查项：${report.summary.passedChecks}/${report.summary.totalChecks} 通过`);
  lines.push('');
  lines.push('## 矩阵指标');
  lines.push('');
  lines.push('| 台账 | 网络 | 视口 | 展开 p95 | 最大 | 首帧比最小 | 首屏 KiB 最大 | 未呈现占比最大 | 可筛选 p95 | 长任务最大 | 帧间隔 p95 |');
  lines.push('| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |');
  for (const cell of report.matrix) {
    lines.push(`| ${cell.dataset} | ${cell.network} | ${cell.viewport} | ${cell.openStats.p95Ms}ms | ${cell.maxLatency}ms | ${cell.ratioMin} | ${cell.byteStats.totalKiBMax} | ${(cell.byteStats.unpresentedRatioMax * 100).toFixed(2)}% | ${cell.listReadyStats.p95Ms}ms | ${cell.interaction?.longTaskMaxMs ?? '–'}ms | ${cell.interaction?.frameIntervalP95Ms ?? '–'}ms |`);
  }
  lines.push('');
  lines.push('## 边界与字段一致性');
  lines.push('');
  lines.push(`- 空检索：${JSON.stringify(report.boundaries.empty)}`);
  lines.push(`- 单构件：${report.boundaries.single?.matches.matches ? 'PASS' : 'FAIL'}（${report.boundaries.single?.key}）`);
  lines.push(`- 重复编号条目：${report.boundaries.duplicates.length} 条，错配 ${report.boundaries.duplicates.filter((item) => !item.matches).length} 条`);
  for (const field of report.fields) {
    lines.push(`- ${field.dataset}：核对 ${field.requested}/${field.totalLedger} 条、${field.fieldCheckCount}/${field.requested * 12} 个字段检查，错配 ${field.mismatchCount}，点击失败 ${field.failureCount ?? 0}，照片尺寸失败 ${field.photoFailures}`);
  }
  lines.push('');
  lines.push('## 规模与内存');
  lines.push('');
  lines.push(`- 展开 p95 增长上限比值：${report.scale.openGrowthMaxRatio ?? '–'} / ${LIMITS.openScaleGrowthMax}`);
  lines.push(`- 可筛选 p95 增长上限比值：${report.scale.readyGrowthMaxRatio ?? '–'} / ${LIMITS.readyScaleGrowthMax}`);
  lines.push(`- 三倍量渲染进程峰值 RSS：${report.memory.rendererPeakMiB} MiB / ${LIMITS.rendererMemoryMiB} MiB；进程树合计 ${report.memory.treePeakMiB} MiB（共享页重复计数，仅记录）`);
  lines.push(`- 视口/网络切换：${report.conditionSwitch.pass ? 'PASS' : 'FAIL'}，切换后展开 ${report.conditionSwitch.switchedLatencyMs}ms`);
  lines.push('');
  lines.push('## 检查明细');
  lines.push('');
  for (const item of report.checks) {
    lines.push(`- ${item.pass ? '✅' : '❌'} ${item.name}${item.detail ? ` — ${item.detail}` : ''}`);
  }
  lines.push('');
  writeFileSync(join(ART, 'acceptance.md'), lines.join('\n'), 'utf8');
}

async function main() {
  const rootManifest = readJson('data/ledger/manifest.json');
  const build = readJson('dist/build-info.json');
  const executablePath = findChromium();
  check('找到可用真实 Chromium', existsSync(executablePath), executablePath);
  const server = await startServer();
  console.log(`[acceptance] server ${server.baseUrl}`);
  const browser = await chromium.launch({
    executablePath,
    headless: true,
    env: makeBrowserEnv(),
    args: [
      '--no-sandbox',
      '--disable-dev-shm-usage',
      '--disable-gpu',
      '--disable-setuid-sandbox',
      '--disable-extensions',
      '--disable-background-networking',
      '--disable-default-apps',
      '--disable-component-update',
      '--disable-sync',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-software-rasterizer',
      '--no-proxy-server',
      '--disable-features=BackForwardCache,Translate,OptimizationHints',
      '--js-flags=--max-old-space-size=512',
    ],
  });
  const browserVersion = browser.version();
  const browserInfo = {
    name: 'Chromium',
    version: browserVersion,
    executablePath,
    headless: true,
    launchArgs: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu', '--no-proxy-server'],
    chineseFont: join(ROOT, 'runtime', 'fonts', 'wqy-microhei.ttc'),
  };
  writeFileSync(join(ART, 'started.json'), `${JSON.stringify({ startedAt, browserInfo, server: server.baseUrl, datasets: DATASET_IDS }, null, 2)}\n`, 'utf8');

  const matrix = [];
  try {
    for (const dataset of DATASET_IDS) {
      for (const networkKey of Object.keys(NETWORKS)) {
        for (const viewportKey of Object.keys(VIEWPORTS)) {
          console.log(`\n[matrix] ${dataset} ${networkKey} ${viewportKey}`);
          const cell = await runMatrixCell(browser, server.baseUrl, dataset, networkKey, viewportKey);
          matrix.push(cell);
          evaluateMatrixCell(cell);
          writeFileSync(join(ART, 'network-ledger.jsonl'), networkLedger.map((item) => JSON.stringify(item)).join('\n') + '\n', 'utf8');
        }
      }
    }

    console.log('\n[boundary] empty / single / duplicate under restricted tablet');
    const boundaries = await runBoundaryChecks(browser, server.baseUrl);
    const edges = readJson('data/ledger/base/manifest.json').edges;
    check('[R6] 空检索显示空态且无列表行', boundaries.empty?.rows === 0 && Boolean(boundaries.empty?.countText?.includes('0')),
      JSON.stringify(boundaries.empty));
    check('[R6] 单构件结果唯一且字段一致', boundaries.single?.matches.matches === true,
      `${boundaries.single?.key} mismatches=${JSON.stringify(boundaries.single?.matches.mismatches ?? [])}`);
    const duplicateMismatches = boundaries.duplicates.filter((item) => !item.matches).length;
    const expectedDuplicateKeys = edges.duplicateGroups[0].keys;
    const duplicateKeysSeen = new Set(boundaries.duplicates.map((item) => item.key));
    const duplicateRoundsComplete = boundaries.byteSummaries.length > 0 &&
      boundaries.duplicates.length === boundaries.byteSummaries.length * expectedDuplicateKeys.length;
    check('[R6] 重复编号每条按台账行结论一致', duplicateMismatches === 0 && duplicateRoundsComplete &&
      expectedDuplicateKeys.every((key) => duplicateKeysSeen.has(key)),
      boundaries.duplicates.map((item) => `${item.key}:${item.actualConclusion}`).join(' | '));
    const boundaryP95 = timingStats(boundaries.samples.map((sample) => sample.latencyMs)).p95Ms;
    const boundaryMax = Math.max(0, ...boundaries.samples.map((sample) => sample.latencyMs));
    check('[R6] 边界形态受限平板展开 p95≤1200ms 且 max≤2500ms', boundaryP95 <= LIMITS.restrictedOpenP95Ms && boundaryMax <= LIMITS.openMaxMs,
      `p95=${boundaryP95} max=${boundaryMax} n=${boundaries.samples.length}`);
    check('[R6] 边界形态首屏字节与未呈现占比仍达标', boundaries.byteSummaries.every((item) => item.totalBytes <= LIMITS.firstScreenBytes && item.unpresentedRatio <= LIMITS.unpresentedRatioMax),
      `maxKiB=${Math.max(...boundaries.byteSummaries.map((item) => item.totalKiB))} ratioMax=${Math.max(...boundaries.byteSummaries.map((item) => item.unpresentedRatio))}`);
    check('[R6] 边界流程无错误', boundaries.errors.length === 0, JSON.stringify(boundaries.errors));

    console.log('\n[fields] full ledger field consistency');
    const fields = [];
    for (const dataset of FIELD_DATASET_IDS) {
      const fieldReport = await runFieldConsistency(browser, server.baseUrl, dataset);
      fields.push(fieldReport);
      check(`[R4] ${dataset} 面板尺寸/材料/结论等逐字段零错配`,
        fieldReport.mismatchCount === 0 && fieldReport.failureCount === 0 && fieldReport.fieldCheckCount === fieldReport.requested * 12,
        `checked=${fieldReport.requested}/${fieldReport.totalLedger} fields=${fieldReport.fieldCheckCount}/${fieldReport.requested * 12} mismatches=${fieldReport.mismatchCount} clickFailures=${fieldReport.failureCount} photoFailures=${fieldReport.photoFailures}`);
    }

    console.log('\n[switch] viewport and network switch');
    const conditionSwitch = await runConditionSwitch(browser, server.baseUrl);
    check('[R8] 同产物切换平板视口与受限网络后仍可展开', conditionSwitch.pass,
      `switched=${conditionSwitch.switchedLatencyMs}ms ratio=${conditionSwitch.ratio}`);

    console.log('\n[scale/memory] triple workload and RSS sampling');
    const memory = await runMemoryWorkload(browser, server.baseUrl, executablePath);
    check('[R5] 三倍量渲染进程峰值常驻内存≤512MiB', memory.rendererPeakMiB <= LIMITS.rendererMemoryMiB,
      `renderer=${memory.rendererPeakMiB}MiB tree=${memory.treePeakMiB}MiB`);

    const scale = { openGrowthByCell: {}, readyGrowthByCell: {} };
    for (const networkKey of Object.keys(NETWORKS)) {
      for (const viewportKey of Object.keys(VIEWPORTS)) {
        const baseCell = matrix.find((cell) => cell.dataset === 'base' && cell.network === networkKey && cell.viewport === viewportKey);
        const tripleCell = matrix.find((cell) => cell.dataset === 'triple' && cell.network === networkKey && cell.viewport === viewportKey);
        if (!baseCell || !tripleCell) continue;
        const key = `${networkKey}/${viewportKey}`;
        scale.openGrowthByCell[key] = Number((tripleCell.openStats.p95Ms / Math.max(0.1, baseCell.openStats.p95Ms)).toFixed(3));
        scale.readyGrowthByCell[key] = Number((tripleCell.listReadyStats.p95Ms / Math.max(0.1, baseCell.listReadyStats.p95Ms)).toFixed(3));
      }
    }
    scale.openGrowthMaxRatio = Number(Math.max(0, ...Object.values(scale.openGrowthByCell)).toFixed(3));
    scale.readyGrowthMaxRatio = Number(Math.max(0, ...Object.values(scale.readyGrowthByCell)).toFixed(3));
    check('[R5] 三倍量首次展开 p95 增幅≤1.6×', scale.openGrowthMaxRatio <= LIMITS.openScaleGrowthMax,
      JSON.stringify(scale.openGrowthByCell));
    check('[R5] 三倍量首屏可读/可筛选 p95 增幅≤1.5×', scale.readyGrowthMaxRatio <= LIMITS.readyScaleGrowthMax,
      JSON.stringify(scale.readyGrowthByCell));

    const passedChecks = checks.filter((item) => item.pass).length;
    const report = {
      schema: 'demolition-component-workbench-acceptance/v1',
      generatedAt: new Date().toISOString(),
      startedAt,
      command: 'node scripts/acceptance.mjs',
      config: { loads: LOADS, opens: OPENS, smoke: SMOKE, fieldAll: FIELD_ALL, datasetIds: DATASET_IDS, fieldDatasetIds: FIELD_DATASET_IDS, limits: LIMITS, viewports: VIEWPORTS, networks: NETWORKS },
      environment: { node: process.version, platform: process.platform, arch: process.arch },
      build,
      browser: browserInfo,
      data: rootManifest,
      checks,
      matrix,
      boundaries,
      fields,
      scale,
      memory,
      conditionSwitch,
      summary: { pass: passedChecks === checks.length, passedChecks, totalChecks: checks.length },
    };
    writeFileSync(join(ART, 'results.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
    writeFileSync(join(ART, 'network-ledger.jsonl'), networkLedger.map((item) => JSON.stringify(item)).join('\n') + '\n', 'utf8');
    buildMarkdown(report);
    console.log(`\n[acceptance] ${report.summary.pass ? 'PASS' : 'FAIL'} ${passedChecks}/${checks.length} checks`);
    console.log(`[acceptance] report ${join(ART, 'acceptance.md')}`);
    await browser.close();
    server.child.kill('SIGTERM');
    process.exitCode = report.summary.pass ? 0 : 1;
  } catch (error) {
    console.error('[acceptance fatal]', error);
    writeFileSync(join(ART, 'fatal.json'), `${JSON.stringify({ error: String(error && error.stack || error), at: new Date().toISOString() }, null, 2)}\n`, 'utf8');
    await browser.close().catch(() => {});
    server.child.kill('SIGTERM');
    process.exitCode = 1;
  }
}

main();
