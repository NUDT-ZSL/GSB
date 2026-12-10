// 布局专项：冷启动与二次访问（复用同一上下文缓存）测量 CLS 与读数块矩形位移。
import { chromium } from 'playwright';
import { BASE_URL, CHROMIUM_PATH, NETWORKS, VIEWPORTS, expectedTextFor } from './audit-config.mjs';

async function launchProbe({ scale, networkId, viewportId, warm }) {
  const network = NETWORKS[networkId];
  const viewport = VIEWPORTS[viewportId];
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
  const client = await context.newCDPSession(page);
  await client.send('Network.enable');
  await client.send('Network.emulateNetworkConditions', {
    offline: false,
    downloadThroughput: network.downloadBytesPerSec,
    uploadThroughput: network.uploadBytesPerSec,
    latency: network.latencyMs,
  });

  await page.addInitScript(() => {
    window.__CLS__ = [];
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (!entry.hadRecentInput) window.__CLS__.push({ value: entry.value, startTime: entry.startTime });
      }
    }).observe({ type: 'layout-shift', buffered: true });
  });

  const suffix = warm ? 'warm' : 'cold';
  await page.goto(`${BASE_URL}/?scale=${scale}&audit=layout-${suffix}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForFunction(() => window.__AUDIT__ !== undefined, { timeout: 15000 });

  // 取初始面板读数块：取值前骨架已渲染，取值后再测，验证文本替换不位移。
  const rectsFirst = await page.evaluate(() =>
    [...document.querySelectorAll('.readout-block')].map((block) => {
      const rect = block.getBoundingClientRect();
      return { key: block.dataset.key, x: rect.x, y: rect.y, width: rect.width, height: rect.height };
    }),
  );

  // 切换到另一块面板再切回，触发真实文本替换。
  const tabs = await page.$$eval('.panel-tab', (nodes) => nodes.map((node) => node.dataset.panelId));
  const second = tabs[1] ?? tabs[0];
  await page.evaluate((panelId) => window.__AUDIT__.enterPanel(panelId), second);
  await page.waitForFunction(
    (panelId) =>
      window.__AUDIT__.getEvents().some((event) => event.type === 'panel_ready' && event.panelId === panelId),
    second,
  );
  await page.evaluate((panelId) => window.__AUDIT__.enterPanel(panelId), 'scope-1');
  await page.waitForFunction(
    () =>
      window.__AUDIT__.getEvents().filter((event) => event.type === 'panel_ready' && event.panelId === 'scope-1')
        .length >= 2,
  );

  const rectsReturn = await page.evaluate(() =>
    [...document.querySelectorAll('.readout-block')].map((block) => {
      const rect = block.getBoundingClientRect();
      return { key: block.dataset.key, x: rect.x, y: rect.y, width: rect.width, height: rect.height };
    }),
  );
  const expectedScope = expectedTextFor('scope-1');
  const domCheck = await page.evaluate((expected) => {
    return [...document.querySelectorAll('.readout-block')].map((block) => ({
      key: block.dataset.key,
      text: block.querySelector('.readout-value').textContent,
      expected: expected[block.dataset.key] ?? null,
      matches: block.querySelector('.readout-value').textContent === expected[block.dataset.key],
    }));
  }, expectedScope);

  const clsEntries = await page.evaluate(() => window.__CLS__);
  const cls = clsEntries.reduce((sum, entry) => sum + entry.value, 0);
  await page.evaluate(async () => {
    await window.__AUDIT__.releaseActive();
  });
  await browser.close();

  const maxRectDeltaPx = maxDelta(rectsFirst, rectsReturn);
  return {
    bootState: suffix,
    cls: round(cls),
    maxRectDeltaPx: round(maxRectDeltaPx),
    rectsBefore: rectsFirst,
    rectsAfter: rectsReturn,
    readoutsPresentAtMeasurement: domCheck.every((item) => item.text && item.text !== '—' && item.matches),
  };
}

function maxDelta(before, after) {
  const afterByKey = new Map(after.map((rect) => [rect.key, rect]));
  let max = 0;
  for (const rect of before) {
    const other = afterByKey.get(rect.key);
    if (!other) continue;
    for (const dim of ['x', 'y', 'width', 'height']) {
      max = Math.max(max, Math.abs(rect[dim] - other[dim]));
    }
  }
  return max;
}

export async function measureLayout({ scale, networkId, viewportId }) {
  const cold = await launchProbe({ scale, networkId, viewportId, warm: false });
  const warm = await launchProbe({ scale, networkId, viewportId, warm: true });
  const maxRectDeltaPx = Math.max(cold.maxRectDeltaPx, warm.maxRectDeltaPx);
  const screenshotPath = `artifacts/screenshots/layout__${scale}__${networkId}__${viewportId}.png`;
  await captureScreenshot({ scale, networkId, viewportId, screenshotPath });
  return {
    layoutId: `layout__${scale}__${networkId}__${viewportId}`,
    scale,
    network: NETWORKS[networkId],
    viewport: VIEWPORTS[viewportId],
    cold,
    warm,
    maxRectDeltaPx: round(maxRectDeltaPx),
    screenshotPath,
    pass: cold.cls <= 0.05 && warm.cls <= 0.05 && maxRectDeltaPx === 0,
  };
}

function round(value) {
  return Math.round(value * 1_000_000) / 1_000_000;
}

async function captureScreenshot({ scale, networkId, viewportId, screenshotPath }) {
  const network = NETWORKS[networkId];
  const viewport = VIEWPORTS[viewportId];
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
  const client = await context.newCDPSession(page);
  await client.send('Network.enable');
  await client.send('Network.emulateNetworkConditions', {
    offline: false,
    downloadThroughput: network.downloadBytesPerSec,
    uploadThroughput: network.uploadBytesPerSec,
    latency: network.latencyMs,
  });
  await page.goto(`${BASE_URL}/?scale=${scale}&audit=layout-shot`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForFunction(() => window.__AUDIT__ !== undefined, { timeout: 15000 });
  await page.screenshot({ path: screenshotPath, fullPage: false });
  await browser.close();
}

export { expectedTextFor };
