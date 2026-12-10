import { chromium } from 'playwright';
import { spawn } from 'node:child_process';
import {
  appendFileSync,
  createWriteStream,
  existsSync,
  mkdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const EVIDENCE_DIR = path.resolve(ROOT, '..', 'artifacts', 'trail');
const SCREENSHOT_DIR = path.join(EVIDENCE_DIR, 'screenshots');
const PORT = Number(process.env.TRAIL_PORT || 43117);
const BASE_URL = `http://127.0.0.1:${PORT}`;
const BUILD_MATRIX = path.join(EVIDENCE_DIR, 'build-matrix.json');
const RESULTS_FILE = path.join(EVIDENCE_DIR, 'browser-results.json');
const SCENARIO_JSONL = path.join(EVIDENCE_DIR, 'scenario-results.jsonl');
const LEDGER_JSONL = path.join(EVIDENCE_DIR, 'resource-ledger.jsonl');
const SAMPLES_JSONL = path.join(EVIDENCE_DIR, 'interaction-samples.jsonl');
const CLS_JSONL = path.join(EVIDENCE_DIR, 'cls-events.jsonl');
const SERVER_LOG = path.join(EVIDENCE_DIR, 'server.log');
const ACCESS_LOG = path.join(EVIDENCE_DIR, 'server-access.jsonl');
const CHROMIUM_LIBS = path.join(ROOT, 'runtime', 'chromium-libs', 'usr', 'lib', 'x86_64-linux-gnu');

if (existsSync(CHROMIUM_LIBS)) {
  process.env.LD_LIBRARY_PATH = `${CHROMIUM_LIBS}${process.env.LD_LIBRARY_PATH ? `:${process.env.LD_LIBRARY_PATH}` : ''}`;
}

const NETWORK_PROFILE = {
  offline: false,
  latency: 150,
  downloadThroughput: Math.round((1.5 * 1_000_000) / 8),
  uploadThroughput: Math.round((1.5 * 1_000_000) / 8),
};

const PROFILES = [
  {
    id: 'high-tablet',
    label: '高配巡检平板视口',
    viewport: { width: 1280, height: 800 },
    deviceScaleFactor: 1,
    hasTouch: false,
    isMobile: false,
    cpuThrottlingRate: 0,
  },
  {
    id: 'low-handheld',
    label: '低配手持终端视口',
    viewport: { width: 390, height: 844 },
    deviceScaleFactor: 2,
    hasTouch: true,
    isMobile: true,
    userAgent:
      'Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36',
    cpuThrottlingRate: 0,
  },
];

const THRESHOLDS = {
  lite: { p95Ms: 50, maxMs: 200, overRatio: 0.02, firstBytesKiB: 260, interactiveMs: 2000 },
  full: { p95Ms: 90, maxMs: 350, overRatio: 0.02, firstBytesKiB: 900, interactiveMs: 4000 },
};
const CLS_LIMIT = 0.1;
const EXPECTED_COUNTS = { 1: { points: 600, photos: 250, climate: 90, annotations: 40 }, 3: { points: 1800, photos: 750, climate: 270, annotations: 120 } };

const CLS_INIT_SCRIPT = `
window.__AUDIT_CLS__ = [];
try {
  const observer = new PerformanceObserver((list) => {
    for (const entry of list.getEntries()) {
      window.__AUDIT_CLS__.push({
        value: entry.value,
        startTime: entry.startTime,
        hadRecentInput: entry.hadRecentInput,
        sources: (entry.sources || []).map((source) => ({
          nodeName: source.node && source.node.nodeName ? source.node.nodeName : null,
          id: source.node && source.node.id ? source.node.id : '',
          className: source.node && typeof source.node.className === 'string' ? source.node.className : '',
          previousRects: (source.previousRects || []).map((rect) => ({ x: rect.x, y: rect.y, width: rect.width, height: rect.height })),
          currentRects: (source.currentRects || []).map((rect) => ({ x: rect.x, y: rect.y, width: rect.width, height: rect.height })),
        })),
      });
    }
  });
  observer.observe({ type: 'layout-shift', buffered: true });
} catch (error) {
  window.__AUDIT_CLS_ERROR__ = String(error);
}
window.__AUDIT_PAGE_ERRORS__ = [];
window.addEventListener('error', (event) => window.__AUDIT_PAGE_ERRORS__.push(String(event.message)));
window.addEventListener('unhandledrejection', (event) => window.__AUDIT_PAGE_ERRORS__.push(String(event.reason && event.reason.message ? event.reason.message : event.reason)));
`;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function ensureEvidenceDirs() {
  mkdirSync(EVIDENCE_DIR, { recursive: true });
  mkdirSync(SCREENSHOT_DIR, { recursive: true });
  for (const file of [SCENARIO_JSONL, LEDGER_JSONL, SAMPLES_JSONL, CLS_JSONL, ACCESS_LOG]) {
    rmSync(file, { force: true });
  }
  writeFileSync(CLS_JSONL, '');
}

function startServer() {
  const logStream = createWriteStream(SERVER_LOG, { flags: 'w' });
  const child = spawn(process.execPath, [path.join(ROOT, 'scripts', 'serve.mjs')], {
    cwd: ROOT,
    env: { ...process.env, TRAIL_PORT: String(PORT), TRAIL_EVIDENCE_DIR: EVIDENCE_DIR },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  child.stdout.on('data', (chunk) => logStream.write(chunk));
  child.stderr.on('data', (chunk) => logStream.write(chunk));
  return child;
}

async function waitForServer(timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${BASE_URL}/health`);
      if (response.ok) return await response.json();
      lastError = new Error(`health status ${response.status}`);
    } catch (error) {
      lastError = error;
    }
    await sleep(250);
  }
  throw new Error(`静态服务未就绪: ${lastError?.message ?? lastError}`);
}

function resolveChromium() {
  const executablePath = chromium.executablePath();
  if (existsSync(executablePath)) return executablePath;
  const fallback = '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';
  if (existsSync(fallback)) return fallback;
  throw new Error('未找到真实 Chromium 可执行文件');
}

function classifyResource(url, resourceType) {
  let pathname = url;
  try { pathname = new URL(url).pathname; } catch { /* keep raw */ }
  const lower = pathname.toLowerCase();
  if (pathname.endsWith('/index.html') || pathname === '/' || pathname.endsWith('/')) {
    return { role: 'app-document', firstVisibleTrajectoryView: true, category: 'initial-shell' };
  }
  if (lower.includes('/assets/react-runtime-')) return { role: 'react-runtime', firstVisibleTrajectoryView: true, category: 'initial-shell' };
  if (lower.includes('/assets/index-')) return { role: 'app-core-entry', firstVisibleTrajectoryView: true, category: 'initial-shell' };
  if (lower.endsWith('.css') && lower.includes('/assets/')) return { role: 'app-styles', firstVisibleTrajectoryView: true, category: 'initial-shell' };
  if (lower.includes('/map/terrain-full.svg')) return { role: 'full-map-terrain-layer', firstVisibleTrajectoryView: true, category: 'map-view' };
  if (lower.includes('climatepanel') || lower.includes('climate-data')) return { role: 'climate-facet-resource', firstVisibleTrajectoryView: false, category: 'lazy-climate' };
  if (lower.includes('photopanel') || lower.includes('photo-catalog') || lower.includes('catalogs-')) return { role: 'photo-panel-resource', firstVisibleTrajectoryView: false, category: 'lazy-photo' };
  if (lower.includes('/photos/thumb-')) return { role: 'photo-thumbnail', firstVisibleTrajectoryView: false, category: 'photo-assets' };
  if (lower.includes('/photos/photo-')) return { role: 'photo-lightbox-image', firstVisibleTrajectoryView: false, category: 'photo-lightbox' };
  if (lower.endsWith('/sw.js')) return { role: 'offline-service-worker', firstVisibleTrajectoryView: false, category: 'offline' };
  if (lower.endsWith('/sw-manifest.json')) return { role: 'offline-manifest', firstVisibleTrajectoryView: false, category: 'offline' };
  return { role: 'other-resource', firstVisibleTrajectoryView: resourceType === 'document' || resourceType === 'stylesheet' || resourceType === 'script', category: 'other' };
}

function attachNetwork(page) {
  const records = new Map();
  const bodyJobs = [];
  page.on('request', (request) => {
    const url = request.url();
    const record = records.get(url) || { url };
    record.method = request.method();
    record.resourceType = request.resourceType();
    record.requestCount = (record.requestCount || 0) + 1;
    records.set(url, record);
  });
  page.on('response', (response) => {
    const url = response.url();
    let record = records.get(url);
    if (!record) {
      record = { url };
      records.set(url, record);
    }
    record.status = response.status();
    record.contentType = response.headers()['content-type'] || '';
    record.contentLengthHeader = Number(response.headers()['content-length'] || 0);
    record.responseHeaders = response.headers();
    const job = response.body()
      .then((body) => { record.bodyBytes = body.length; })
      .catch(() => { record.bodyBytes = record.contentLengthHeader || 0; });
    bodyJobs.push(job);
  });
  page.on('requestfailed', (request) => {
    const url = request.url();
    const record = records.get(url) || { url };
    record.failed = request.failure()?.errorText || 'request-failed';
    records.set(url, record);
  });
  return { records, bodyJobs };
}

async function readCls(page) {
  return page.evaluate(() => {
    const entries = window.__AUDIT_CLS__ || [];
    const summarize = (list) => list.reduce((sum, entry) => sum + entry.value, 0);
    return {
      count: entries.length,
      total: summarize(entries),
      excludingRecentInput: summarize(entries.filter((entry) => !entry.hadRecentInput)),
      events: entries.map((entry) => ({
        value: entry.value,
        startTime: entry.startTime,
        hadRecentInput: entry.hadRecentInput,
        sources: entry.sources,
      })),
      observerError: window.__AUDIT_CLS_ERROR__ || null,
    };
  });
}

async function readElementRects(page) {
  return page.evaluate(() => {
    const selectors = ['[data-testid="map-stage"]', '[data-testid="map-canvas"]', '.app-header', '.bottom-dock', '[data-testid="route-summary"]'];
    const result = {};
    for (const selector of selectors) {
      const element = document.querySelector(selector);
      if (!element) { result[selector] = null; continue; }
      const rect = element.getBoundingClientRect();
      result[selector] = { x: rect.x, y: rect.y, width: rect.width, height: rect.height };
    }
    return result;
  });
}

async function waitForReady(page, timeoutMs = 20000) {
  await page.waitForFunction(() => Boolean(window.__TRAIL_STATE__ && window.__TRAIL_STATE__.ready), null, { timeout: timeoutMs });
  return page.evaluate(() => ({ ...window.__TRAIL_STATE__ }));
}

async function runInteractionWorkload(page, condition) {
  await page.evaluate(() => window.__TRAIL_PERF__?.reset());
  const stage = page.locator('[data-testid="map-stage"]');
  const box = await stage.boundingBox();
  if (!box) throw new Error('地图舞台缺少布局盒');
  const centerX = box.x + box.width / 2;
  const centerY = box.y + box.height * 0.55;

  await page.mouse.move(centerX, centerY);
  await page.keyboard.down('Shift');
  await page.mouse.move(centerX, centerY + 42);
  await page.mouse.down({ button: 'left' });
  const zoomDistance = Math.min(142, box.height * 0.3);
  for (let index = 1; index <= 52; index += 1) {
    const progress = index / 40;
    const x = centerX + Math.sin(progress * Math.PI * 2) * 18;
    const y = centerY + 42 - zoomDistance * progress;
    await page.mouse.move(x, y);
    await sleep(14);
  }
  await page.mouse.up({ button: 'left' });
  await page.keyboard.up('Shift');

  const panX = box.x + box.width * 0.32;
  const panY = box.y + box.height * 0.62;
  await page.mouse.move(panX, panY);
  await page.mouse.down({ button: 'left' });
  for (let index = 1; index <= 72; index += 1) {
    const progress = index / 56;
    const x = panX + Math.sin(progress * Math.PI * 3) * box.width * 0.18;
    const y = panY + Math.cos(progress * Math.PI * 2) * box.height * 0.12 + progress * 28;
    await page.mouse.move(x, y);
    await sleep(12);
  }
  await page.mouse.up({ button: 'left' });

  await page.click('[data-testid="dock-photos"]');
  await page.waitForSelector('[data-testid="photo-panel"]', { state: 'visible', timeout: 15000 });
  await page.waitForSelector('[data-testid="photo-thumb"]', { state: 'visible', timeout: 20000 });
  await page.selectOption('[data-testid="photo-segment-filter"]', 'seg-west-ridge');
  await page.waitForFunction(() => document.querySelectorAll('[data-testid="photo-thumb"]').length > 0, null, { timeout: 10000 });
  const photoCountText = await page.locator('[data-testid="photo-count"]').innerText();
  const westPhotoCount = await page.locator('[data-testid="photo-thumb"]').count();

  await page.locator('[data-testid="photo-thumb"]').first().click();
  await page.waitForSelector('[data-testid="photo-lightbox"]', { state: 'visible', timeout: 10000 });
  const lightboxImage = page.locator('[data-testid="lightbox-image"]');
  await page.waitForFunction(() => {
    const image = document.querySelector('[data-testid="lightbox-image"]');
    return Boolean(image && image.complete && image.naturalWidth > 0);
  }, null, { timeout: 15000 });
  const firstLightboxSrc = await lightboxImage.getAttribute('src');

  let expandedTransitions = 1;
  for (let index = 0; index < 11; index += 1) {
    const previousSrc = await lightboxImage.getAttribute('src');
    await page.click('[data-testid="lightbox-next"]');
    await page.waitForFunction((oldSrc) => {
      const image = document.querySelector('[data-testid="lightbox-image"]');
      return Boolean(image && image.getAttribute('src') !== oldSrc && image.complete && image.naturalWidth > 0);
    }, previousSrc, { timeout: 15000 });
    expandedTransitions += 1;
    await sleep(35);
  }
  const finalLightboxSrc = await lightboxImage.getAttribute('src');
  await sleep(250);

  const threshold = THRESHOLDS[condition] || THRESHOLDS.lite;
  const stats = await page.evaluate((thresholdMs) => window.__TRAIL_PERF__?.getStats(thresholdMs) ?? null, threshold.p95Ms);
  return {
    stats,
    photo: {
      photoCountText,
      visibleWestThumbnails: westPhotoCount,
      firstLightboxSrc,
      finalLightboxSrc,
      expandedTransitions,
      lightboxLoaded: Boolean(firstLightboxSrc && finalLightboxSrc),
    },
  };
}

async function runScenario(build, profile, browser) {
  const scenarioId = `${build.key}-${profile.id}`;
  const expected = EXPECTED_COUNTS[build.scale];
  const context = await browser.newContext({
    viewport: profile.viewport,
    deviceScaleFactor: profile.deviceScaleFactor,
    hasTouch: profile.hasTouch,
    isMobile: profile.isMobile,
    ...(profile.userAgent ? { userAgent: profile.userAgent } : {}),
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
  });
  const page = await context.newPage();
  const consoleErrors = [];
  const pageErrors = [];
  page.on('console', (message) => { if (message.type() === 'error') consoleErrors.push(message.text()); });
  page.on('pageerror', (error) => pageErrors.push(error.message));

  await context.addInitScript(CLS_INIT_SCRIPT);
  const cdp = await context.newCDPSession(page);
  await cdp.send('Network.enable');
  await cdp.send('Network.emulateNetworkConditions', NETWORK_PROFILE);
  if (profile.cpuThrottlingRate > 0) {
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: profile.cpuThrottlingRate });
  }

  const network = attachNetwork(page);
  const url = `${BASE_URL}${build.mountPrefix}`;
  const navigationResponse = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
  const initialState = await waitForReady(page);
  await page.waitForLoadState('load', { timeout: 15000 }).catch(() => undefined);
  await sleep(350);
  await Promise.allSettled(network.bodyJobs);

  const timingEntries = await page.evaluate(() => performance.getEntriesByType('resource').map((entry) => ({
    name: entry.name,
    startTime: entry.startTime,
    responseEnd: entry.responseEnd,
    transferSize: entry.transferSize,
    encodedBodySize: entry.encodedBodySize,
    decodedBodySize: entry.decodedBodySize,
    initiatorType: entry.initiatorType,
  })));
  const navigationTiming = await page.evaluate(() => {
    const entry = performance.getEntriesByType('navigation')[0];
    return entry ? {
      startTime: entry.startTime,
      responseStart: entry.responseStart,
      domContentLoadedEventEnd: entry.domContentLoadedEventEnd,
      loadEventEnd: entry.loadEventEnd,
      transferSize: entry.transferSize,
      encodedBodySize: entry.encodedBodySize,
      decodedBodySize: entry.decodedBodySize,
    } : null;
  });
  const clsFirst = await readCls(page);
  const rectsBefore = await readElementRects(page);
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, `${scenarioId}-initial.png`), fullPage: false });

  const timingByUrl = new Map(timingEntries.map((entry) => [entry.name, entry]));
  const initialResources = [...network.records.values()].map((record) => ({
    url: record.url,
    method: record.method,
    resourceType: record.resourceType,
    status: record.status ?? null,
    contentType: record.contentType,
    bodyBytes: record.bodyBytes ?? record.contentLengthHeader ?? 0,
    contentLengthHeader: record.contentLengthHeader || 0,
    failed: record.failed || null,
    timing: timingByUrl.get(record.url) || null,
    classification: classifyResource(record.url, record.resourceType),
  }));

  const firstScreenBodyBytes = initialResources.reduce((sum, resource) => sum + resource.bodyBytes, 0);
  const firstScreenTransferBytes = timingEntries.reduce((sum, entry) => sum + (entry.transferSize || 0), 0) + (navigationTiming?.transferSize || 0);
  const forbiddenFirstScreen = initialResources.filter((resource) => {
    if (!resource.classification.firstVisibleTrajectoryView) {
      return /climate/i.test(resource.url) || /\/photos\/photo-/.test(new URL(resource.url).pathname);
    }
    return false;
  });
  const servedBuildId = navigationResponse?.headers()['x-build-id'] || null;
  const footerBuildId = await page.locator('[data-testid="build-badge"]').getAttribute('data-build-id');
  const footerCondition = await page.locator('[data-testid="build-badge"]').getAttribute('data-condition');

  const workload = await runInteractionWorkload(page, build.condition);
  const interactionStats = workload.stats;

  await page.click('[data-testid="lightbox-close"]');
  await page.waitForSelector('[data-testid="photo-lightbox"]', { state: 'detached', timeout: 5000 });
  await page.click('[data-testid="panel-close"]');
  await page.waitForSelector('[data-testid="photo-panel"]', { state: 'detached', timeout: 5000 });

  const wheelBox = await page.locator('[data-testid="map-stage"]').boundingBox();
  const wheelScaleBefore = await page.evaluate(() => window.__TRAIL_STATE__?.view?.scale ?? 0);
  if (wheelBox) {
    await page.mouse.move(wheelBox.x + wheelBox.width / 2, wheelBox.y + wheelBox.height / 2);
    await page.mouse.wheel(0, -260);
    await sleep(280);
  }
  const wheelScaleAfter = await page.evaluate(() => window.__TRAIL_STATE__?.view?.scale ?? 0);
  const wheelZoomPass = wheelScaleAfter > wheelScaleBefore * 1.05;

  const viewBeforeClimate = await page.evaluate(() => window.__TRAIL_STATE__?.view ?? null);
  const rectsBeforeClimate = await readElementRects(page);
  await page.click('[data-testid="dock-climate"]');
  await page.waitForSelector('[data-testid="climate-panel"]', { state: 'visible', timeout: 15000 });
  await page.waitForFunction(() => document.querySelectorAll('[data-testid="climate-facet"]').length === 6, null, { timeout: 20000 });
  const climateCountText = await page.locator('[data-testid="climate-count"]').innerText();
  await page.click('[data-testid="climate-metric-temp"]');
  await sleep(180);
  await page.click('[data-testid="climate-metric-rain"]');
  await sleep(180);
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, `${scenarioId}-climate.png`), fullPage: false });
  await page.click('[data-testid="panel-close"]');
  await page.waitForSelector('[data-testid="climate-panel"]', { state: 'detached', timeout: 5000 });
  await sleep(220);
  const viewAfterClimate = await page.evaluate(() => window.__TRAIL_STATE__?.view ?? null);
  const rectsAfterClimate = await readElementRects(page);
  const viewPreserved = Boolean(viewBeforeClimate && viewAfterClimate)
    && Math.abs(viewBeforeClimate.scale - viewAfterClimate.scale) < 1e-9
    && Math.abs(viewBeforeClimate.offsetX - viewAfterClimate.offsetX) < 1e-9
    && Math.abs(viewBeforeClimate.offsetY - viewAfterClimate.offsetY) < 1e-9;
  const canvasRectPreserved = JSON.stringify(rectsBeforeClimate['[data-testid="map-canvas"]']) === JSON.stringify(rectsAfterClimate['[data-testid="map-canvas"]']);

  await page.click('[data-testid="dock-annotations"]');
  await page.waitForSelector('[data-testid="annotation-panel"]', { state: 'visible', timeout: 10000 });
  await page.selectOption('[data-testid="annotation-segment-filter"]', 'seg-west-ridge');
  await page.waitForFunction(() => document.querySelectorAll('[data-testid="annotation-item"]').length > 0, null, { timeout: 10000 });
  const westAnnotationCount = await page.locator('[data-testid="annotation-item"]').count();
  await page.selectOption('[data-testid="annotation-segment-filter"]', 'all');

  const runTag = `${scenarioId}-${Date.now()}`;
  const createdTitle = `验收新增标注-${runTag}`;
  const editedTitle = '护栏紧固复查-已复核';
  const offlineTitle = `离线会话标注-${runTag}`;

  await page.click('[data-testid="annotation-new"]');
  await page.waitForSelector('[data-testid="annotation-editor"]', { state: 'visible', timeout: 5000 });
  await page.fill('[data-testid="annotation-title-input"]', createdTitle);
  await page.fill('[data-testid="annotation-body-input"]', '真实 Chromium 操作会话创建：轨迹、标注与本机持久化可用。');
  await page.click('[data-testid="annotation-save"]');
  await page.waitForFunction((title) => [...document.querySelectorAll('[data-testid="annotation-item"]')].some((item) => item.textContent?.includes(title)), createdTitle, { timeout: 10000 });
  const stateAfterCreate = await page.evaluate(() => ({ ...window.__TRAIL_STATE__ }));

  await page.locator('[data-testid="annotation-item"]').first().click();
  await page.waitForFunction(() => document.querySelector('[data-testid="annotation-title-input"]')?.value === '护栏紧固复查', null, { timeout: 5000 });
  await page.fill('[data-testid="annotation-title-input"]', editedTitle);
  await page.click('[data-testid="annotation-save"]');
  await page.waitForFunction((title) => [...document.querySelectorAll('[data-testid="annotation-item"]')].some((item) => item.textContent?.includes(title)), editedTitle, { timeout: 10000 });
  const storageKey = `trail-patrol-annotations:${build.condition}:scale-${build.scale}`;
  const storageAfterEdit = await page.evaluate((key) => window.localStorage.getItem(key) || '', storageKey);
  const annotationPersistence = storageAfterEdit.includes(createdTitle) && storageAfterEdit.includes(editedTitle);
  await page.click('[data-testid="panel-close"]');

  await page.reload({ waitUntil: 'load', timeout: 30000 });
  await waitForReady(page);
  await sleep(500);
  const clsSecond = await readCls(page);
  const secondBuildId = await page.locator('[data-testid="build-badge"]').getAttribute('data-build-id');
  await page.waitForFunction(() => Boolean(navigator.serviceWorker?.controller), null, { timeout: 10000 }).catch(() => undefined);
  await sleep(800);

  await page.click('[data-testid="dock-annotations"]');
  await page.waitForSelector('[data-testid="annotation-panel"]', { state: 'visible', timeout: 10000 });
  await page.waitForFunction((title) => document.body.innerText.includes(title), createdTitle, { timeout: 10000 });
  await page.click('[data-testid="panel-close"]');

  await cdp.send('Network.emulateNetworkConditions', { ...NETWORK_PROFILE, offline: true });
  await page.waitForFunction(() => document.querySelector('[data-testid="online-status"]')?.textContent?.includes('离线可读'), null, { timeout: 5000 });
  await page.click('[data-testid="dock-annotations"]');
  await page.waitForSelector('[data-testid="annotation-panel"]', { state: 'visible', timeout: 10000 });
  await page.click('[data-testid="annotation-new"]');
  await page.waitForSelector('[data-testid="annotation-editor"]', { state: 'visible', timeout: 5000 });
  await page.selectOption('[data-testid="annotation-segment-filter"]', 'all');
  await page.fill('[data-testid="annotation-title-input"]', offlineTitle);
  await page.fill('[data-testid="annotation-body-input"]', '断网状态下在已加载地图上创建并保存标注。');
  await page.click('[data-testid="annotation-save"]');
  await page.waitForFunction((title) => [...document.querySelectorAll('[data-testid="annotation-item"]')].some((item) => item.textContent?.includes(title)), offlineTitle, { timeout: 10000 });
  await page.click('[data-testid="panel-close"]');

  await page.reload({ waitUntil: 'commit', timeout: 15000 });
  await waitForReady(page, 15000);
  await sleep(500);
  const offlineState = await page.evaluate(() => ({ ...window.__TRAIL_STATE__ }));
  await page.click('[data-testid="dock-annotations"]');
  await page.waitForSelector('[data-testid="annotation-panel"]', { state: 'visible', timeout: 10000 });
  await page.waitForFunction((titles) => document.body.innerText.includes(titles.offline) && document.body.innerText.includes(titles.created), { offline: offlineTitle, created: createdTitle }, { timeout: 10000 });
  const offlineAnnotationReadable = true;
  const offlineNavigator = await page.evaluate(() => ({
    online: navigator.onLine,
    indicatorText: document.querySelector('[data-testid="online-status"]')?.textContent?.trim() || null,
  }));
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, `${scenarioId}-offline.png`), fullPage: false });
  await cdp.send('Network.emulateNetworkConditions', NETWORK_PROFILE);

  const canvasNonBlank = await page.evaluate(() => {
    const canvas = document.querySelector('[data-testid="map-canvas"]');
    if (!canvas) return false;
    const context = canvas.getContext('2d');
    if (!context) return false;
    const data = context.getImageData(0, 0, Math.min(canvas.width, 240), Math.min(canvas.height, 160)).data;
    let nonWhite = 0;
    for (let index = 0; index < data.length; index += 4) {
      if (data[index + 3] > 0 && (data[index] < 245 || data[index + 1] < 245 || data[index + 2] < 245)) nonWhite += 1;
    }
    return nonWhite > 500;
  });

  const thresholdConfig = THRESHOLDS[build.condition];
  const stats = interactionStats;
  const interactionChecks = {
    sampleCount: stats?.count ?? 0,
    p95Ms: stats?.p95 ?? null,
    maxMs: stats?.max ?? null,
    overThresholdCount: stats?.overThreshold ?? null,
    overRatio: stats?.overRatio ?? null,
    p95Pass: Boolean(stats && stats.p95 <= thresholdConfig.p95Ms),
    maxPass: Boolean(stats && stats.max <= thresholdConfig.maxMs),
    ratioPass: Boolean(stats && stats.overRatio <= thresholdConfig.overRatio),
    sampleCountPass: Boolean(stats && stats.count >= 80),
  };

  const features = {
    trajectory: {
      pass: initialState.renderedPoints === expected.points && offlineState.renderedPoints === expected.points && canvasNonBlank && wheelZoomPass,
      initialRenderedPoints: initialState.renderedPoints,
      offlineRenderedPoints: offlineState.renderedPoints,
      expectedPoints: expected.points,
      canvasNonBlank,
      wheelZoom: { pass: wheelZoomPass, scaleBefore: wheelScaleBefore, scaleAfter: wheelScaleAfter },
    },
    annotationCreateEdit: {
      pass: Boolean(createdTitle && editedTitle && annotationPersistence && stateAfterCreate.renderedAnnotations === expected.annotations + 1),
      createdTitle,
      editedTitle,
      storageKey,
      persistence: annotationPersistence,
      countAfterCreate: stateAfterCreate.renderedAnnotations,
      expectedSeedCount: expected.annotations,
      westSegmentCount: westAnnotationCount,
    },
    photoView: {
      pass: Boolean(workload.photo.photoCountText.includes(String(expected.photos)) && workload.photo.visibleWestThumbnails > 0 && workload.photo.lightboxLoaded && workload.photo.expandedTransitions === 12),
      ...workload.photo,
      expectedPhotos: expected.photos,
    },
    climateFacet: {
      pass: climateCountText.includes(String(expected.climate)),
      countText: climateCountText,
      expectedClimate: expected.climate,
      facetCount: 6,
      metricSwitch: true,
    },
    offlineTrajectoryAnnotations: {
      pass: Boolean(offlineState.ready && offlineState.renderedPoints === expected.points && offlineAnnotationReadable && offlineNavigator.online === false),
      offlineTitle,
      createdTitle,
      readyAtMs: offlineState.readyAtMs,
      navigatorAfterReload: offlineNavigator,
    },
    viewPreservation: { pass: viewPreserved && canvasRectPreserved, before: viewBeforeClimate, after: viewAfterClimate, canvasRectPreserved },
  };
  const firstScreenChecks = {
    resources: initialResources.map((resource) => ({
      url: resource.url,
      pathname: (() => { try { return new URL(resource.url).pathname; } catch { return resource.url; } })(),
      role: resource.classification.role,
      category: resource.classification.category,
      firstVisibleTrajectoryView: resource.classification.firstVisibleTrajectoryView,
      resourceType: resource.resourceType,
      status: resource.status,
      bodyBytes: resource.bodyBytes,
      transferSize: resource.timing?.transferSize ?? null,
      encodedBodySize: resource.timing?.encodedBodySize ?? null,
    })),
    bodyBytes: firstScreenBodyBytes,
    transferBytes: firstScreenTransferBytes,
    bodyKiB: Number((firstScreenBodyBytes / 1024).toFixed(2)),
    transferKiB: Number((firstScreenTransferBytes / 1024).toFixed(2)),
    requestCount: initialResources.length,
    readyAtMs: initialState.readyAtMs,
    bytesLimitKiB: thresholdConfig.firstBytesKiB,
    interactiveLimitMs: thresholdConfig.interactiveMs,
    bytesPass: firstScreenBodyBytes <= thresholdConfig.firstBytesKiB * 1024,
    interactivePass: typeof initialState.readyAtMs === 'number' && initialState.readyAtMs <= thresholdConfig.interactiveMs,
    forbiddenCount: forbiddenFirstScreen.length,
    forbiddenEntries: forbiddenFirstScreen.map((resource) => ({ url: resource.url, role: resource.classification.role, bodyBytes: resource.bodyBytes })),
    servedBuildId,
    footerBuildId,
    provenancePass: servedBuildId === build.buildId && footerBuildId === build.buildId && footerCondition === build.condition && secondBuildId === build.buildId,
    navigationTiming,
    rectsBefore,
  };

  const clsChecks = {
    firstTotal: clsFirst.total,
    firstExcludingRecentInput: clsFirst.excludingRecentInput,
    firstEventCount: clsFirst.count,
    secondTotal: clsSecond.total,
    secondExcludingRecentInput: clsSecond.excludingRecentInput,
    secondEventCount: clsSecond.count,
    limit: CLS_LIMIT,
    firstPass: clsFirst.total <= CLS_LIMIT,
    secondPass: clsSecond.total <= CLS_LIMIT,
    firstEvents: clsFirst.events,
    secondEvents: clsSecond.events,
    rectsAfterClimate,
  };

  const requiredFeatureKeys = ['trajectory', 'annotationCreateEdit', 'photoView', 'offlineTrajectoryAnnotations'];
  const missingRequiredCount = requiredFeatureKeys.filter((key) => !features[key].pass).length;
  const pageFeatureFailureCount = Object.values(features).filter((feature) => !feature.pass).length;
  const scenarioPass = firstScreenChecks.bytesPass
    && firstScreenChecks.interactivePass
    && firstScreenChecks.forbiddenCount === 0
    && firstScreenChecks.provenancePass
    && clsChecks.firstPass
    && clsChecks.secondPass
    && interactionChecks.p95Pass
    && interactionChecks.maxPass
    && interactionChecks.ratioPass
    && interactionChecks.sampleCountPass
    && missingRequiredCount === 0
    && pageFeatureFailureCount === 0
    && pageErrors.length === 0;

  const result = {
    id: scenarioId,
    observedAt: new Date().toISOString(),
    build: {
      key: build.key,
      condition: build.condition,
      scale: build.scale,
      buildId: build.buildId,
      mountPrefix: build.mountPrefix,
      outDir: build.outDir,
      sourceFingerprint: build.sourceFingerprint,
      artifactFingerprint: build.artifactFingerprint,
      totalDistBytes: build.totalBytes,
    },
    profile,
    browser: { name: chromium.name(), version: browser.version(), executablePath: resolveChromium() },
    network: NETWORK_PROFILE,
    coldCache: true,
    firstScreen: firstScreenChecks,
    cls: clsChecks,
    interaction: interactionChecks,
    features,
    missingRequiredCount,
    pageFeatureFailureCount,
    pageErrors,
    consoleErrors: consoleErrors.slice(0, 30),
    screenshots: {
      initial: path.relative(ROOT, path.join(SCREENSHOT_DIR, `${scenarioId}-initial.png`)),
      climate: path.relative(ROOT, path.join(SCREENSHOT_DIR, `${scenarioId}-climate.png`)),
      offline: path.relative(ROOT, path.join(SCREENSHOT_DIR, `${scenarioId}-offline.png`)),
    },
    pass: scenarioPass,
  };

  for (const resource of network.records.values()) {
    appendFileSync(LEDGER_JSONL, `${JSON.stringify({
      scenarioId,
      buildKey: build.key,
      condition: build.condition,
      scale: build.scale,
      profileId: profile.id,
      url: resource.url,
      method: resource.method,
      resourceType: resource.resourceType,
      status: resource.status ?? null,
      bodyBytes: resource.bodyBytes ?? resource.contentLengthHeader ?? 0,
      requestCount: resource.requestCount || 1,
      failed: resource.failed || null,
      classification: classifyResource(resource.url, resource.resourceType),
    })}\n`);
  }
  for (const sample of stats?.samples ?? []) {
    appendFileSync(SAMPLES_JSONL, `${JSON.stringify({ scenarioId, buildKey: build.key, condition: build.condition, scale: build.scale, profileId: profile.id, ...sample })}\n`);
  }
  for (const event of clsFirst.events) appendFileSync(CLS_JSONL, `${JSON.stringify({ scenarioId, navigation: 'first', ...event })}\n`);
  for (const event of clsSecond.events) appendFileSync(CLS_JSONL, `${JSON.stringify({ scenarioId, navigation: 'second', ...event })}\n`);
  appendFileSync(SCENARIO_JSONL, `${JSON.stringify(result)}\n`);
  return result;
}

async function main() {
  ensureEvidenceDirs();
  if (!existsSync(BUILD_MATRIX)) throw new Error('缺少构建矩阵，请先运行 npm run build:all');
  const matrix = JSON.parse(readFileSync(BUILD_MATRIX, 'utf8'));
  const server = startServer();
  let serverExited = false;
  server.on('exit', () => { serverExited = true; });
  try {
    await waitForServer();
    const results = [];
    for (const build of matrix.builds) {
      for (const profile of PROFILES) {
        const scenarioId = `${build.key}-${profile.id}`;
        console.log(`[audit] start ${scenarioId} ${build.buildId}`);
        let browser = null;
        try {
          const executablePath = resolveChromium();
          browser = await chromium.launch({
            executablePath,
            headless: true,
            args: [
              '--no-sandbox',
              '--disable-dev-shm-usage',
              '--no-proxy-server',
              '--disable-gpu',
              '--disable-background-timer-throttling',
              '--disable-renderer-backgrounding',
              '--disable-backgrounding-occluded-windows',
              '--disable-features=BackForwardCache,Translate,OptimizationHints',
            ],
          });
          const result = await runScenario(build, profile, browser);
          results.push(result);
          console.log(`[audit] ${scenarioId} pass=${result.pass} bytes=${result.firstScreen.bodyKiB}KiB ready=${result.firstScreen.readyAtMs?.toFixed(0)}ms p95=${result.interaction.p95Ms} cls=${result.cls.firstTotal.toFixed(4)}/${result.cls.secondTotal.toFixed(4)} missing=${result.missingRequiredCount}`);
        } catch (error) {
          const failure = {
            id: scenarioId,
            observedAt: new Date().toISOString(),
            build: { key: build.key, condition: build.condition, scale: build.scale, buildId: build.buildId, mountPrefix: build.mountPrefix },
            profile,
            pass: false,
            fatalError: error instanceof Error ? { message: error.message, stack: error.stack } : String(error),
          };
          results.push(failure);
          appendFileSync(SCENARIO_JSONL, `${JSON.stringify(failure)}\n`);
          console.error(`[audit] FAIL ${scenarioId}:`, error);
        } finally {
          await browser?.close().catch(() => undefined);
        }
        await sleep(1500);
      }
    }
    const browserVersion = results.find((result) => result.browser?.version)?.browser.version ?? 'unknown';
    const executablePath = resolveChromium();
    writeFileSync(RESULTS_FILE, `${JSON.stringify({ generatedAt: new Date().toISOString(), browserVersion, executablePath, network: NETWORK_PROFILE, profiles: PROFILES, results }, null, 2)}\n`);
    const failed = results.filter((result) => !result.pass);
    console.log(`[audit] complete: ${results.length - failed.length}/${results.length} scenarios passed`);
    if (failed.length > 0) process.exitCode = 1;
  } finally {
    server.kill('SIGTERM');
    await sleep(300);
    if (!serverExited) server.kill('SIGKILL');
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
