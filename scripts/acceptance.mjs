import { spawn, execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const scriptDir = dirname(fileURLToPath(import.meta.url));
const root = join(scriptDir, '..');
const artifactsDir = join(root, 'artifacts');
mkdirSync(artifactsDir, { recursive: true });
const tempDir = join(root, '.tmp');
mkdirSync(tempDir, { recursive: true });
process.env.TMPDIR = tempDir;
process.env.TMP = tempDir;
process.env.TEMP = tempDir;

const PORT = Number(process.env.ACCEPT_PORT ?? 4219);
const baseUrl = `http://127.0.0.1:${PORT}`;
const chromeCandidates = [
  process.env.CHROME_PATH,
  '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
  join(process.env.HOME ?? '', '.cache/ms-playwright/chromium-1255/chrome-linux64/chrome'),
].filter(Boolean);
const executablePath = chromeCandidates.find((candidate) => existsSync(candidate)) ?? chromium.executablePath();
const extraLibDir = '/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu';

const bandwidthProfiles = {
  common: { offline: false, latency: 20, downloadThroughput: 4 * 1024 * 1024, uploadThroughput: 1024 * 1024 },
  restricted: { offline: false, latency: 180, downloadThroughput: 128 * 1024, uploadThroughput: 64 * 1024 },
};
const viewports = {
  desktop: { width: 1440, height: 900 },
  tablet: { width: 820, height: 1180 },
};
const KIB = 1024;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function sha256File(path) {
  return createHash('sha256').update(readFileSync(path)).digest('hex');
}

function percentile(values, ratio) {
  if (values.length === 0) return Number.POSITIVE_INFINITY;
  const sorted = [...values].sort((left, right) => left - right);
  const index = Math.min(sorted.length - 1, Math.ceil(sorted.length * ratio) - 1);
  return sorted[index];
}

function startServer() {
  const child = spawn(process.execPath, ['scripts/serve.mjs'], {
    cwd: root,
    env: { ...process.env, PORT: String(PORT) },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let logs = '';
  child.stdout.on('data', (chunk) => { logs += chunk.toString(); });
  child.stderr.on('data', (chunk) => { logs += chunk.toString(); });

  return new Promise((resolve, reject) => {
    const started = Date.now();
    const timer = setInterval(async () => {
      try {
        const response = await fetch(`${baseUrl}/__gsb/health`);
        if (response.ok) {
          clearInterval(timer);
          resolve(child);
        }
      } catch {
        if (Date.now() - started > 15000) {
          clearInterval(timer);
          child.kill('SIGKILL');
          reject(new Error(`静态服务启动超时：${logs}`));
        }
      }
    }, 100);
  });
}

async function stopServer(child) {
  if (!child || child.killed) return;
  child.kill('SIGTERM');
  await sleep(300);
  if (!child.killed) child.kill('SIGKILL');
}

async function createMeter(page, bandwidth) {
  const client = await page.context().newCDPSession(page);
  await client.send('Network.enable');
  const condition = bandwidthProfiles[bandwidth];
  console.log('[meter] throttle', bandwidth, JSON.stringify(condition));
  await client.send('Network.emulateNetworkConditions', condition);
  const requests = new Map();
  let totalBytes = 0;

  client.on('Network.requestWillBeSent', (event) => {
    requests.set(event.requestId, {
      requestId: event.requestId,
      url: event.request.url,
      method: event.request.method,
      type: event.type,
      status: null,
      encodedBytes: 0,
      fromCache: false,
      failed: false,
    });
  });
  client.on('Network.responseReceived', (event) => {
    const record = requests.get(event.requestId);
    if (record) {
      record.status = event.response.status;
      record.fromCache = Boolean(event.response.fromDiskCache || event.response.fromPrefetchCache);
    }
  });
  client.on('Network.loadingFinished', (event) => {
    const record = requests.get(event.requestId);
    if (record) {
      record.encodedBytes = event.encodedDataLength ?? 0;
      totalBytes += record.encodedBytes;
    }
  });
  client.on('Network.loadingFailed', (event) => {
    const record = requests.get(event.requestId);
    if (record) record.failed = true;
  });

  return {
    client,
    get bytes() { return totalBytes; },
    requests: () => [...requests.values()],
    mark: () => ({ bytes: totalBytes, ids: new Set(requests.keys()) }),
    newSince: (mark) => [...requests.values()].filter((record) => !mark.ids.has(record.requestId)),
  };
}

async function settleFrame(page) {
  await page.evaluate(() => new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(resolve, 35)));
  }));
}

async function openWorkbench(browser, scenario) {
  const context = await browser.newContext({
    viewport: viewports[scenario.viewport],
    deviceScaleFactor: 1,
    hasTouch: scenario.viewport === 'tablet',
  });
  const page = await context.newPage();
  const consoleErrors = [];
  const pageErrors = [];
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text());
  });
  page.on('pageerror', (error) => pageErrors.push(error.message));

  const meter = await createMeter(page, scenario.bandwidth);
  const url = `${baseUrl}/profile?profile=${scenario.profileId}&scale=${scenario.scaleIndex ?? 2}&legend=${scenario.legendEnabled ?? 1}`;
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForSelector('html[data-gsb-ready="true"]', { timeout: 12000 });
  await settleFrame(page);
  await sleep(80);
  const timing = await page.evaluate(() => window.__GSB_WORKBENCH__?.getReadyTiming() ?? null);

  return {
    context,
    page,
    meter,
    consoleErrors,
    pageErrors,
    firstReadyMs: Number.isFinite(timing?.readyAtMs) ? timing.readyAtMs : null,
    firstBytes: meter.bytes,
  };
}

async function signature(page) {
  return page.evaluate(() => window.__GSB_WORKBENCH__.getStateSignature());
}

async function runRoundTrip(session) {
  const { page, meter } = session;
  const before = await signature(page);
  const bytesBefore = meter.bytes;

  await page.getByTestId('nav-legend').click();
  await page.waitForSelector('[data-testid="legend-page"]', { state: 'visible', timeout: 5000 });
  await page.waitForSelector('[data-testid="legend-sheet-image"]', { state: 'visible', timeout: 5000 });
  await page.evaluate(async () => {
    const image = document.querySelector('[data-testid="legend-sheet-image"]');
    if (image && !image.complete) await new Promise((resolve) => { image.onload = resolve; image.onerror = resolve; });
  });
  await settleFrame(page);

  const returnStarted = Date.now();
  await page.getByTestId('nav-profile').click();
  await page.waitForFunction(
    () => document.documentElement.dataset.gsbRoute === 'profile' && document.documentElement.dataset.gsbReady === 'true',
    undefined,
    { timeout: 5000 },
  );
  await settleFrame(page);
  const returnMs = Date.now() - returnStarted;

  const after = await signature(page);
  const geometryComparison = await page.evaluate(
    ({ beforeGeometry, afterGeometry }) => window.__GSB_WORKBENCH__.compareGeometrySignature(beforeGeometry, afterGeometry),
    { beforeGeometry: before.geometry, afterGeometry: after.geometry },
  );

  const stateFields = ['route', 'profileId', 'scaleIndex', 'legendEnabled', 'scaleLabel', 'legendVersion', 'legendContentId', 'togglePressed', 'mapTransform'];
  const changedFields = stateFields.filter((field) => JSON.stringify(before[field]) !== JSON.stringify(after[field]));
  return {
    returnMs,
    bytesDelta: meter.bytes - bytesBefore,
    changedFields,
    geometryComparison,
    before: { scaleIndex: before.scaleIndex, legendEnabled: before.legendEnabled, route: before.route },
    after: { scaleIndex: after.scaleIndex, legendEnabled: after.legendEnabled, route: after.route },
  };
}

async function runZoomCycle(page, options = {}) {
  const sequence = options.sequence ?? [3, 4, 3, 2, 1, 0, 1, 2, 3, 2, 1, 0, 1, 2];
  const initial = await signature(page);
  const firstByTier = new Map([[initial.scaleIndex, initial.geometry]]);
  const nodeLatencies = [];
  const geometryComparisons = [];
  const startedAt = Date.now();

  for (const targetTier of sequence) {
    const revisionBefore = await page.getAttribute('#profile-svg', 'data-zoom-revision');
    const started = Date.now();
    await page.getByTestId(`scale-tier-${targetTier}`).click();
    await page.waitForFunction(
      (previousRevision) => document.querySelector('#profile-svg')?.dataset.zoomRevision !== previousRevision,
      revisionBefore,
      { timeout: 3000 },
    );
    await settleFrame(page);
    nodeLatencies.push(Date.now() - started);

    const current = await signature(page);
    if (!firstByTier.has(targetTier)) {
      firstByTier.set(targetTier, current.geometry);
    } else {
      const comparison = await page.evaluate(
        ({ beforeGeometry, afterGeometry }) => window.__GSB_WORKBENCH__.compareGeometrySignature(beforeGeometry, afterGeometry),
        { beforeGeometry: firstByTier.get(targetTier), afterGeometry: current.geometry },
      );
      geometryComparisons.push({ tier: targetTier, ...comparison });
    }
  }
  await sleep(120);
  const timings = await page.evaluate(() => window.__GSB_WORKBENCH__.zoomTimings);
  const maxGeometryDelta = geometryComparisons.reduce((max, item) => Math.max(max, item.maxCenterDeltaPx), 0);
  const attributeErrors = geometryComparisons.flatMap((item) => item.attributeMismatches);
  const missingErrors = geometryComparisons.flatMap((item) => item.missingIds);

  return {
    switchCount: nodeLatencies.length,
    wallMs: Date.now() - startedAt,
    nodeLatencies,
    p95NodeMs: percentile(nodeLatencies, 0.95),
    maxNodeMs: Math.max(...nodeLatencies),
    stallsOver500: nodeLatencies.filter((value) => value > 500).length,
    paintTimings: timings.map((item) => item.paintMs),
    p95PaintMs: percentile(timings.map((item) => item.paintMs), 0.95),
    maxPaintMs: timings.length ? Math.max(...timings.map((item) => item.paintMs)) : 0,
    geometryComparisons,
    maxGeometryDeltaPx: maxGeometryDelta,
    attributeErrors,
    missingErrors,
  };
}

async function runMarkerCheck(page) {
  const report = await page.evaluate(() => window.__GSB_WORKBENCH__.getMarkerReport());
  await page.getByTestId('scale-tier-0').click();
  await settleFrame(page);
  const lowScaleReport = await page.evaluate(() => window.__GSB_WORKBENCH__.getMarkerReport());
  const pairDistances = [];
  const byGroup = new Map();
  for (const marker of lowScaleReport.domGroups) {
    const group = byGroup.get(marker.groupId) ?? [];
    group.push(marker);
    byGroup.set(marker.groupId, group);
  }
  for (const group of byGroup.values()) {
    for (let index = 0; index < group.length; index += 1) {
      for (let other = index + 1; other < group.length; other += 1) {
        pairDistances.push(Math.hypot(group[index].x - group[other].x, group[index].y - group[other].y));
      }
    }
  }
  await page.getByTestId('scale-tier-2').click();
  await settleFrame(page);
  return {
    expected: report.expected,
    rowCount: report.rowCount,
    domGroupCount: report.domGroupCount,
    uniqueOccurrenceRows: new Set(report.rows.map((row) => row.occurrenceId)).size,
    minDuplicateDotDistancePx: pairDistances.length ? Math.min(...pairDistances) : null,
  };
}

function auditLegendRequests(requests) {
  const byPath = new Map();
  for (const request of requests) {
    let pathname;
    try { pathname = new URL(request.url).pathname; } catch { continue; }
    if (!pathname.startsWith('/legend/')) continue;
    const record = byPath.get(pathname) ?? { path: pathname, count: 0, encodedBytes: 0, statuses: [], methods: new Set() };
    record.count += 1;
    record.encodedBytes += request.encodedBytes;
    if (request.status !== null) record.statuses.push(request.status);
    record.methods.add(request.method);
    byPath.set(pathname, record);
  }
  return [...byPath.values()].map((record) => ({ ...record, methods: [...record.methods] }));
}

function addCheck(checks, id, label, ok, actual, limit) {
  checks.push({ id, label, ok: Boolean(ok), actual, limit });
  if (!ok) console.error(`  FAIL ${id}: ${label} | actual=${JSON.stringify(actual)} limit=${JSON.stringify(limit)}`);
  else console.log(`  PASS ${id}: ${label} (${JSON.stringify(actual)})`);
}

function resetLegendVersion(version = 'v1') {
  try {
    execFileSync(process.execPath, ['scripts/switch-legend.mjs', version, '--target=dist'], { cwd: root, stdio: 'pipe' });
  } catch (error) {
    console.warn(`[acceptance] reset legend ${version} failed: ${error.message}`);
  }
}

async function runScenario(browser, definition) {
  console.log(`\n[scenario] ${definition.name} ${definition.viewport}/${definition.bandwidth}/${definition.profileId}`);
  const checks = [];
  const session = await openWorkbench(browser, definition);
  const { page, meter } = session;
  const roundTrip = await runRoundTrip(session);
  const zoom = await runZoomCycle(page, definition.zoom ?? {});
  const markers = definition.profileId === 'duplicate-marks' ? await runMarkerCheck(page) : { expected: 0, rowCount: 0, domGroupCount: 0, uniqueOccurrenceRows: 0, minDuplicateDotDistancePx: null };
  const consistency = await page.evaluate(() => window.__GSB_WORKBENCH__.getConsistencyReport());
  const legendRequests = auditLegendRequests(meter.requests());
  const toggle = page.getByTestId('legend-toggle');
  const toggleEnabled = await toggle.isEnabled();
  const mapBox = await page.getByTestId('profile-map').boundingBox();
  const emptyStateVisible = definition.profileId === 'empty-profile'
    ? await page.getByTestId('empty-profile-state').isVisible()
    : false;
  const consoleErrorCount = session.consoleErrors.length + session.pageErrors.length;

  addCheck(checks, 'first-ready', '首屏完整可交互时刻', session.firstReadyMs <= definition.limits.firstReadyMs, `${session.firstReadyMs?.toFixed(1)} ms`, `<= ${definition.limits.firstReadyMs} ms`);
  addCheck(checks, 'first-bytes', '完整时刻前资源字节', session.firstBytes <= definition.limits.firstBytes, `${(session.firstBytes / KIB).toFixed(1)} KiB`, `<= ${definition.limits.firstBytes / KIB} KiB`);
  addCheck(checks, 'return-wait', '往返返回呈现等待', roundTrip.returnMs <= definition.limits.returnMs, `${roundTrip.returnMs.toFixed(1)} ms`, `<= ${definition.limits.returnMs} ms`);
  addCheck(checks, 'return-bytes', '每次往返新增取得字节', roundTrip.bytesDelta <= definition.limits.roundTripBytes, `${(roundTrip.bytesDelta / KIB).toFixed(2)} KiB`, `<= ${definition.limits.roundTripBytes / KIB} KiB`);
  addCheck(checks, 'state-preserved', '返回后剖面/档位/开关/变换一致', roundTrip.changedFields.length === 0, roundTrip.changedFields, '[]');
  addCheck(checks, 'return-geometry', '往返几何签名一致', roundTrip.geometryComparison.maxCenterDeltaPx <= 1.5 && roundTrip.geometryComparison.attributeMismatches.length === 0 && roundTrip.geometryComparison.missingIds.length === 0, roundTrip.geometryComparison, 'maxCenter<=1.5px, no attribute/missing');
  addCheck(checks, 'zoom-p95', '缩放切换等待 P95', zoom.p95NodeMs <= 350, `${zoom.p95NodeMs.toFixed(1)} ms`, '<= 350 ms');
  addCheck(checks, 'zoom-max', '单次档位切换可辨识上限', zoom.maxNodeMs <= 900, `${zoom.maxNodeMs.toFixed(1)} ms`, '<= 900 ms');
  addCheck(checks, 'zoom-stalls', '连续切换 >500ms 停顿次数', zoom.stallsOver500 <= 3 && zoom.switchCount >= 10, `${zoom.stallsOver500}/${zoom.switchCount}`, '<= 3 and >= 10 switches');
  addCheck(checks, 'zoom-geometry', '返回较小档位几何偏差', zoom.maxGeometryDeltaPx <= 1.5 && zoom.attributeErrors.length === 0 && zoom.missingErrors.length === 0, { maxDeltaPx: zoom.maxGeometryDeltaPx, attributeErrors: zoom.attributeErrors, missing: zoom.missingErrors }, '<= 1.5 px');
  addCheck(checks, 'legend-consistency', '图例-条目-剖面映射零错配/零陈旧', consistency.ok, consistency, 'ok=true, mismatch=0, stale=0');
  addCheck(checks, 'legend-no-repeat', '内容未变图例资源单次完整取得', legendRequests.every((record) => record.count === 1), legendRequests.map((r) => `${r.path}:${r.count}`), 'each /legend resource count=1');
  addCheck(checks, 'toggle-available', '图例开关保持可用', toggleEnabled, toggleEnabled, true);
  addCheck(checks, 'map-not-blank', '图幅存在且具有有效尺寸', Boolean(mapBox && mapBox.width > 500 && mapBox.height > 300), mapBox, 'width>500 height>300');
  addCheck(checks, 'no-browser-errors', '无页面/控制台错误', consoleErrorCount === 0, [...session.consoleErrors, ...session.pageErrors].slice(0, 5), '0');

  if (definition.profileId === 'empty-profile') {
    await toggle.click();
    const pressedOff = await toggle.getAttribute('aria-pressed');
    await toggle.click();
    const pressedOn = await toggle.getAttribute('aria-pressed');
    addCheck(checks, 'empty-toggle-cycle', '空剖面下图例开关可切换并恢复', pressedOff === 'false' && pressedOn === 'true', { pressedOff, pressedOn }, 'false then true');
    addCheck(checks, 'empty-state-visible', '空剖面显示明确空态而非卡死', emptyStateVisible, emptyStateVisible, true);
  }

  if (definition.profileId === 'duplicate-marks') {
    addCheck(checks, 'duplicate-rows', '重复标记逐条列出且不合并丢弃', markers.rowCount === markers.expected && markers.domGroupCount === markers.expected && markers.uniqueOccurrenceRows === markers.expected, markers, `expected=${markers.expected}`);
    addCheck(checks, 'duplicate-no-stack', '重复标记点不堆叠', markers.minDuplicateDotDistancePx !== null && markers.minDuplicateDotDistancePx > 10, markers.minDuplicateDotDistancePx, '> 10 CSS px at smallest tier');
  }

  await session.context.close();
  return {
    name: definition.name,
    profileId: definition.profileId,
    viewport: definition.viewport,
    bandwidth: definition.bandwidth,
    limits: definition.limits,
    metrics: {
      firstReadyMs: session.firstReadyMs,
      firstBytesKiB: session.firstBytes / KIB,
      returnMs: roundTrip.returnMs,
      roundTripBytesKiB: roundTrip.bytesDelta / KIB,
      zoom: {
        switchCount: zoom.switchCount,
        p95NodeMs: zoom.p95NodeMs,
        p95PaintMs: zoom.p95PaintMs,
        maxNodeMs: zoom.maxNodeMs,
        stallsOver500: zoom.stallsOver500,
        maxGeometryDeltaPx: zoom.maxGeometryDeltaPx,
      },
      geometry: {
        roundTrip: roundTrip.geometryComparison,
        zoomComparisons: zoom.geometryComparisons,
      },
      markers,
      consistency,
      legendRequests,
      mapBox,
      consoleErrors: [...session.consoleErrors, ...session.pageErrors].slice(0, 10),
    },
    checks,
    passed: checks.every((check) => check.ok),
  };
}

async function runVersionScenario(browser) {
  console.log('\n[version] same-filename legend replacement v1 -> v2');
  const checks = [];
  execFileSync(process.execPath, ['scripts/switch-legend.mjs', 'v1', '--target=dist'], { cwd: root, stdio: 'pipe' });
  const session = await openWorkbench(browser, { name: 'version-v1', viewport: 'desktop', bandwidth: 'common', profileId: 'single-segment', scaleIndex: 2 });
  const { page, meter } = session;
  const v1 = await page.evaluate(() => window.__GSB_WORKBENCH__.getConsistencyReport());
  addCheck(checks, 'version-v1-consistency', '第一版加载后零错配', v1.ok && v1.contentId === 'lg-v1-base-8bb224', v1, 'contentId=lg-v1-base-8bb224');
  const v1Hashes = await page.evaluate(() => {
    const bundle = window.__GSB_WORKBENCH__.getSnapshot().legend;
    return Object.fromEntries([...bundle.assets.entries()].map(([path, asset]) => [path, asset.hash]));
  });

  execFileSync(process.execPath, ['scripts/switch-legend.mjs', 'v2', '--target=dist'], { cwd: root, stdio: 'pipe' });
  const reloadMark = meter.mark();
  await page.reload({ waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForSelector('html[data-gsb-ready="true"]', { timeout: 12000 });
  await settleFrame(page);
  await sleep(120);

  const v2 = await page.evaluate(() => window.__GSB_WORKBENCH__.getConsistencyReport());
  addCheck(checks, 'version-v2-consistency', '替换后符号/条目/映射逐层一致', v2.ok && v2.contentId === 'lg-v2-replaced-reczz', v2, 'contentId=lg-v2-replaced-reczz, mismatch=0, stale=0');

  const v2State = await page.evaluate(() => {
    const bundle = window.__GSB_WORKBENCH__.getSnapshot().legend;
    return {
      contentId: bundle.manifest.contentId,
      version: bundle.manifest.version,
      manifestHash: bundle.manifestHash,
      hashes: Object.fromEntries([...bundle.assets.entries()].map(([path, asset]) => [path, asset.hash])),
      domReport: window.__GSB_WORKBENCH__.getConsistencyReport(),
    };
  });

  const expectedV2 = {
    'legend-map.json': sha256File(join(root, 'resources/legend-v2/legend-map.json')),
    'legend-sheet.svg': sha256File(join(root, 'resources/legend-v2/legend-sheet.svg')),
    'symbols/Qal.svg': sha256File(join(root, 'resources/legend-v2/symbols/Qal.svg')),
    'symbols/P.svg': sha256File(join(root, 'resources/legend-v2/symbols/P.svg')),
    'symbols/G.svg': sha256File(join(root, 'resources/legend-v2/symbols/G.svg')),
    'symbols/K.svg': sha256File(join(root, 'resources/legend-v2/symbols/K.svg')),
    'symbols/J.svg': sha256File(join(root, 'resources/legend-v2/symbols/J.svg')),
    'symbols/T.svg': sha256File(join(root, 'resources/legend-v2/symbols/T.svg')),
  };
  const runtimeHashes = { ...v2State.hashes, 'legend-map.json': v2State.manifestHash };
  const hashMismatches = Object.entries(expectedV2).filter(([path, expected]) => runtimeHashes[path] !== expected).map(([path]) => path);
  addCheck(checks, 'version-hash-content', '运行时资源哈希与替换后本地文件一致', hashMismatches.length === 0, { hashMismatches, runtime: runtimeHashes }, 'all hashes match resources/legend-v2');

  const unchangedPaths = ['symbols/Qal.svg', 'symbols/P.svg', 'symbols/G.svg'];
  const changedPaths = ['symbols/K.svg', 'symbols/J.svg', 'symbols/T.svg', 'legend-sheet.svg', 'legend-map.json'];
  const reloadRequests = meter.newSince(reloadMark).filter((record) => record.url.includes('/legend/'));
  const requestByPath = new Map();
  for (const request of reloadRequests) {
    const path = new URL(request.url).pathname.replace('/legend/', '');
    const current = requestByPath.get(path) ?? [];
    current.push(request);
    requestByPath.set(path, current);
  }
  const unchangedOutcomes = unchangedPaths.map((path) => {
    const records = requestByPath.get(path) ?? [];
    const reusedByContentCache = records.length === 0;
    const revalidated304 = records.length === 1 && records[0].status === 304;
    return {
      path,
      reusedByContentCache,
      revalidated304,
      records: records.map((record) => ({ status: record.status, bytes: record.encodedBytes })),
    };
  });
  const unchangedRevalidated = unchangedOutcomes.every((outcome) => outcome.reusedByContentCache || outcome.revalidated304);
  const changedRefetched = changedPaths.every((path) => {
    const records = requestByPath.get(path) ?? [];
    return records.length >= 1 && records.some((record) => record.status === 200);
  });
  addCheck(checks, 'version-unchanged-cache-or-304', '未替换同名资源按内容缓存复用或经 304 不完整取得', unchangedRevalidated, unchangedOutcomes, 'content-hash cache reuse (0 requests) or one 304');
  addCheck(checks, 'version-changed-200', '已替换同名资源取得新内容', changedRefetched, Object.fromEntries(changedPaths.map((path) => [path, (requestByPath.get(path) ?? []).map((r) => ({ status: r.status, bytes: r.encodedBytes }))])), 'changed paths have 200');

  const afterUpdateRoundTrip = await runRoundTrip(session);
  addCheck(checks, 'version-roundtrip-state', '新版本往返后不回退旧图层', afterUpdateRoundTrip.changedFields.length === 0 && afterUpdateRoundTrip.bytesDelta <= 200 * KIB && v2.ok, { changedFields: afterUpdateRoundTrip.changedFields, bytesKiB: afterUpdateRoundTrip.bytesDelta / KIB }, 'state preserved and <=200KiB');
  const v2AfterReturn = await page.evaluate(() => window.__GSB_WORKBENCH__.getConsistencyReport());
  addCheck(checks, 'version-after-return', '返回后仍为第二版且零陈旧命中', v2AfterReturn.ok && v2AfterReturn.contentId === 'lg-v2-replaced-reczz' && v2AfterReturn.staleHitCount === 0, v2AfterReturn, 'v2 ok');

  for (const boundaryCase of [
    { profileId: 'empty-profile', layerCount: 0, markerCount: 0 },
    { profileId: 'duplicate-marks', layerCount: 6, markerCount: 8 },
  ]) {
    await page.getByTestId(`profile-tab-${boundaryCase.profileId}`).click();
    await page.waitForFunction(() => document.documentElement.dataset.gsbReady === 'true', undefined, { timeout: 8000 });
    await settleFrame(page);
    const boundaryConsistency = await page.evaluate(() => window.__GSB_WORKBENCH__.getConsistencyReport());
    const markerReport = await page.evaluate(() => window.__GSB_WORKBENCH__.getMarkerReport());
    addCheck(
      checks,
      `version-v2-${boundaryCase.profileId}`,
      `第二版下图例一致性覆盖${boundaryCase.profileId}`,
      boundaryConsistency.ok &&
        boundaryConsistency.contentId === 'lg-v2-replaced-reczz' &&
        boundaryConsistency.layerCount === boundaryCase.layerCount &&
        markerReport.rowCount === boundaryCase.markerCount &&
        markerReport.domGroupCount === boundaryCase.markerCount,
      { boundaryConsistency, markerReport },
      `layerCount=${boundaryCase.layerCount}, markers=${boundaryCase.markerCount}, mismatch=0, stale=0`,
    );
  }

  await session.context.close();
  execFileSync(process.execPath, ['scripts/switch-legend.mjs', 'v1', '--target=dist'], { cwd: root, stdio: 'pipe' });
  return {
    name: 'legend-version-replacement',
    checks,
    passed: checks.every((check) => check.ok),
    metrics: { v1, v2, hashMismatches, reloadLegendRequests: auditLegendRequests(reloadRequests), afterUpdateRoundTrip },
  };
}

function writeReport(report) {
  writeFileSync(join(artifactsDir, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
  const lines = [
    '# GSB 剖面工作台验收报告',
    '',
    `- 生成时间：${report.generatedAt}`,
    `- Chromium：${report.environment.chromiumVersion}`,
    `- 可执行文件：${report.environment.executablePath}`,
    `- 总判定：${report.acceptancePass ? 'PASS' : 'FAIL'}（${report.summary.passedChecks}/${report.summary.totalChecks} 项检查通过）`,
    '',
    '| 场景 | 结果 | 首屏 ms | 首屏 KiB | 返回 ms | 往返 KiB | 缩放 P95 ms | >500ms | 几何偏差 px | 错配/陈旧 |',
    '| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |',
  ];
  for (const scenario of report.scenarios) {
    const m = scenario.metrics;
    const zoom = m.zoom ?? {};
    const consistency = m.consistency ?? {};
    lines.push(`| ${scenario.name} | ${scenario.passed ? 'PASS' : 'FAIL'} | ${m.firstReadyMs?.toFixed(1) ?? '—'} | ${(m.firstBytesKiB ?? 0).toFixed(1)} | ${(m.returnMs ?? 0).toFixed(1)} | ${(m.roundTripBytesKiB ?? 0).toFixed(2)} | ${Number.isFinite(zoom.p95NodeMs) ? zoom.p95NodeMs.toFixed(1) : '—'} | ${zoom.stallsOver500 ?? '—'} | ${(zoom.maxGeometryDeltaPx ?? 0).toFixed(3)} | ${consistency.mismatchCount ?? '—'}/${consistency.staleHitCount ?? '—'} |`);
  }
  for (const version of [report.version]) {
    lines.push('', `## 图例版本替换：${version.passed ? 'PASS' : 'FAIL'}`, '');
    for (const check of version.checks) lines.push(`- [${check.ok ? 'x' : ' '}] ${check.id}: ${check.label} — ${JSON.stringify(check.actual)}`);
  }
  lines.push('', '## 失败检查', '');
  const failures = [...report.scenarios.flatMap((s) => s.checks), ...report.version.checks].filter((check) => !check.ok);
  if (failures.length === 0) lines.push('无。');
  else for (const check of failures) lines.push(`- ${check.id} ${check.label}: ${JSON.stringify(check.actual)}（限制 ${check.limit}）`);
  writeFileSync(join(artifactsDir, 'acceptance-summary.md'), `${lines.join('\n')}\n`, 'utf8');
}

async function main() {
  if (!existsSync(join(root, 'dist', 'index.html'))) {
    throw new Error('dist/index.html 不存在，请先运行 npm run build');
  }
  resetLegendVersion('v1');
  const server = await startServer();
  let browser;
  try {
    browser = await chromium.launch({
      headless: true,
      executablePath,
      args: ['--no-sandbox', '--disable-dev-shm-usage', '--no-proxy-server', '--disable-background-networking', '--disable-sync'],
      env: {
        ...process.env,
        HOME: '/home/liang',
        TMPDIR: tempDir,
        LD_LIBRARY_PATH: [extraLibDir, process.env.LD_LIBRARY_PATH ?? ''].filter(Boolean).join(':'),
      },
    });
    const chromiumVersion = await browser.version();
    console.log(`[acceptance] Chromium ${chromiumVersion} at ${executablePath}`);

    const definitions = [
      {
        name: 'desktop-common-single',
        viewport: 'desktop',
        bandwidth: 'common',
        profileId: 'single-segment',
        scaleIndex: 2,
        limits: { firstReadyMs: 2200, firstBytes: 900 * KIB, returnMs: 600, roundTripBytes: 200 * KIB },
      },
      {
        name: 'tablet-restricted-duplicate',
        viewport: 'tablet',
        bandwidth: 'restricted',
        profileId: 'duplicate-marks',
        scaleIndex: 2,
        limits: { firstReadyMs: 3000, firstBytes: 900 * KIB, returnMs: 1000, roundTripBytes: 200 * KIB },
      },
      {
        name: 'desktop-common-empty',
        viewport: 'desktop',
        bandwidth: 'common',
        profileId: 'empty-profile',
        scaleIndex: 1,
        limits: { firstReadyMs: 2200, firstBytes: 900 * KIB, returnMs: 600, roundTripBytes: 200 * KIB },
        zoom: { sequence: [2, 1, 0, 1, 2, 3, 2, 1, 0, 1] },
      },
      {
        name: 'desktop-common-duplicate-boundary',
        viewport: 'desktop',
        bandwidth: 'common',
        profileId: 'duplicate-marks',
        scaleIndex: 2,
        limits: { firstReadyMs: 2200, firstBytes: 900 * KIB, returnMs: 600, roundTripBytes: 200 * KIB },
        zoom: { sequence: [3, 2, 1, 0, 1, 2, 3, 4, 3, 2] },
      },
    ];

    const onlyScenario = process.env.ACCEPT_ONLY;
    const selectedDefinitions = onlyScenario ? definitions.filter((definition) => definition.name === onlyScenario) : definitions;
    const scenarios = [];
    for (const definition of selectedDefinitions) {
      try {
        scenarios.push(await runScenario(browser, definition));
      } catch (error) {
        console.error(`[acceptance] scenario ${definition.name} fatal`, error);
        scenarios.push({
          name: definition.name,
          profileId: definition.profileId,
          viewport: definition.viewport,
          bandwidth: definition.bandwidth,
          passed: false,
          fatal: error.message,
          stack: error.stack,
          checks: [{ id: 'scenario-fatal', label: '场景执行未抛出异常', ok: false, actual: error.message, limit: 'no exception' }],
          metrics: {},
        });
      }
    }

    let version;
    if (process.env.ACCEPT_SKIP_VERSION === '1') {
      version = { name: 'legend-version-replacement', passed: true, checks: [], metrics: { skipped: true } };
    } else {
      try {
        version = await runVersionScenario(browser);
      } catch (error) {
        console.error('[acceptance] version scenario fatal', error);
        version = {
          name: 'legend-version-replacement',
          passed: false,
          fatal: error.message,
          stack: error.stack,
          checks: [{ id: 'version-fatal', label: '版本场景执行未抛出异常', ok: false, actual: error.message, limit: 'no exception' }],
          metrics: {},
        };
      }
    }

    const allChecks = [...scenarios.flatMap((scenario) => scenario.checks), ...version.checks];
    const report = {
      generatedAt: new Date().toISOString(),
      environment: { node: process.version, chromiumVersion: await browser.version(), executablePath, port: PORT },
      summary: {
        totalChecks: allChecks.length,
        passedChecks: allChecks.filter((check) => check.ok).length,
        failedChecks: allChecks.filter((check) => !check.ok).length,
      },
      acceptancePass: allChecks.every((check) => check.ok),
      scenarios,
      version,
    };
    writeReport(report);
    console.log(`\n[acceptance] ${report.summary.passedChecks}/${report.summary.totalChecks} checks passed; report=${join(artifactsDir, 'acceptance-report.json')}`);
    if (!report.acceptancePass) process.exitCode = 1;
  } finally {
    if (browser) await browser.close().catch(() => {});
    await stopServer(server);
    resetLegendVersion('v1');
  }
}

main().catch((error) => {
  console.error('[acceptance] fatal', error);
  try {
    writeFileSync(join(artifactsDir, 'acceptance-report.json'), `${JSON.stringify({ acceptancePass: false, fatal: error.message, stack: error.stack }, null, 2)}\n`);
  } catch {}
  process.exit(1);
});
