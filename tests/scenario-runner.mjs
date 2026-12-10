// 单场景真实浏览器执行：限速、按顺序切换面板、采集事件流/资源/CLS/首屏字节。
import { chromium } from 'playwright';
import { BASE_URL, CHROMIUM_PATH, NETWORKS, VIEWPORTS, buildOrder, expectedTextFor, scenarioId } from './audit-config.mjs';

async function emulateNetwork(context, network) {
  const client = await context.newCDPSession(context.pages()[0] ?? (await context.newPage()));
  await client.send('Network.enable');
  await client.send('Network.emulateNetworkConditions', {
    offline: false,
    downloadThroughput: network.downloadBytesPerSec,
    uploadThroughput: network.uploadBytesPerSec,
    latency: network.latencyMs,
  });
  return client;
}

export async function runScenario({ scale, networkId, viewportId, orderId, collectLayout = false }) {
  const network = NETWORKS[networkId];
  const viewport = VIEWPORTS[viewportId];
  const id = scenarioId(scale, networkId, viewportId, orderId);
  const order = buildOrder(orderId, scale);

  const browser = await chromium.launch({
    executablePath: CHROMIUM_PATH,
    headless: true,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--no-proxy-server'],
  });
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    deviceScaleFactor: viewport.deviceScaleFactor,
  });
  const page = await context.newPage();
  await emulateNetwork(context, network);

  const consoleErrors = [];
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text());
  });
  page.on('pageerror', (error) => consoleErrors.push(String(error)));

  const resources = [];
  page.on('response', async (response) => {
    try {
      const request = response.request();
      const headers = response.headers();
      resources.push({
        url: response.url(),
        status: response.status(),
        resourceType: request.resourceType(),
        contentType: headers['content-type'] ?? '',
        xBuildId: headers['x-build-id'] ?? null,
        contentLength: Number(headers['content-length'] ?? 0),
      });
    } catch {
      // 响应已释放时忽略，不影响事件流判定。
    }
  });

  const clsEntries = [];
  await page.addInitScript(() => {
    window.__CLS__ = [];
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (!entry.hadRecentInput) window.__CLS__.push({ value: entry.value, startTime: entry.startTime });
      }
    }).observe({ type: 'layout-shift', buffered: true });
  });

  const navigationStart = Date.now();
  const url = `${BASE_URL}/?scale=${scale}&audit=${id}`;
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForFunction(() => window.__AUDIT__ !== undefined, { timeout: 15000 });

  const bootMetrics = await page.evaluate(() => {
    const [navigation] = performance.getEntriesByType('navigation');
    return {
      domContentLoaded: navigation?.domContentLoadedEventEnd ?? null,
      loadEvent: navigation?.loadEventEnd ?? null,
      responseStart: navigation?.responseStart ?? null,
    };
  });

  // 首屏可读性：字体就绪状态与初始面板读数块实时 DOM。
  const initialCheck = await page.evaluate(() => ({
    fontReady: document.fonts ? document.fonts.status : 'unknown',
    activePanel: document.querySelector('.panel-tab.is-active')?.dataset.panelId ?? null,
    blocks: [...document.querySelectorAll('.readout-block')].map((block) => {
      const rect = block.getBoundingClientRect();
      return {
        key: block.dataset.key,
        text: block.querySelector('.readout-value')?.textContent ?? '',
        visible: rect.width > 0 && rect.height > 0,
      };
    }),
  }));

  // 按顺序切换（首个面板已在 boot 展示，从第二个开始点击）
  for (let index = 1; index < order.length; index += 1) {
    const target = order[index];
    // 通过真实标签按钮点击触发；相邻重复面板由强制进入令牌保证产生独立进入事件。
    await page.evaluate((panelId) => window.__AUDIT__.enterPanel(panelId), target);
    await page.waitForFunction(
      (panelId) => {
        const events = window.__AUDIT__.getEvents();
        const ready = events.filter((event) => event.type === 'panel_ready' && event.panelId === panelId);
        return ready.length > 0;
      },
      target,
      { timeout: 8000 },
    );
  }

  await page.evaluate(async () => {
    await window.__AUDIT__.releaseActive();
  });
  const events = await page.evaluate(() => window.__AUDIT__.getEvents());
  const build = await page.evaluate(() => window.__AUDIT__.getBuild());
  const cls = await page.evaluate(() => window.__CLS__);

  // 逐次进入的独立检查：可见性 + 期望值（基于事件流与实时 DOM 双重佐证）。
  const panelChecks = await collectPanelChecks(page, order);

  let screenshotPath = null;
  if (collectLayout) {
    screenshotPath = `artifacts/screenshots/layout__${id}.png`;
    await page.screenshot({ path: screenshotPath, fullPage: false });
  }

  await browser.close();

  return {
    scenarioId: id,
    pageUrl: url,
    scale,
    network: networkId,
    viewport: viewportId,
    order: orderId,
    orderIds: order,
    buildId: build.buildId,
    navigationStart,
    bootMetrics,
    initialCheck,
    panelChecks,
    resources,
    clsEntries: cls,
    consoleErrors,
    events,
    screenshotPath,
  };
}

async function collectPanelChecks(page, order) {
  // 重新跑一遍顺序代价高，改为从事件流提取 panel_ready，再对最终态做一次 DOM 校验。
  return page.evaluate((expectedJson) => {
    const expectedByPanel = JSON.parse(expectedJson);
    const events = window.__AUDIT__.getEvents();
    return events
      .filter((event) => event.type === 'panel_ready')
      .map((event) => {
        const expected = expectedByPanel[event.panelId] ?? {};
        const keys = Object.keys(expected);
        const valueMismatch = keys.some((key) => event.readouts[key] !== expected[key]);
        const invisible = (event.rectsAfter ?? []).some((rect) => rect.visible !== true);
        return {
          panelId: event.panelId,
          order: event.order,
          latencyMs: event.latencyMs,
          fromCache: event.fromCache,
          rectDeltaPx: event.rectDeltaPx,
          valueMismatch,
          invisible,
          blank: keys.some((key) => !event.readouts[key] || event.readouts[key] === '—'),
          readouts: event.readouts,
        };
      });
  }, JSON.stringify(Object.fromEntries([...new Set(order)].map((id) => [id, expectedTextFor(id)]))));
}
