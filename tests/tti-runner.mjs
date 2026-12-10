// 首屏可交互时刻（TTI）测量：冷启动重复多次取中位数，比较基线与三倍规模。
import { chromium } from 'playwright';
import { BASE_URL, CHROMIUM_PATH, NETWORKS, VIEWPORTS, scenarioId } from './audit-config.mjs';

const REPEATS = 5;

async function measureOnce({ scale, networkId, viewportId, tag }) {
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

  const started = performance.now();
  await page.goto(`${BASE_URL}/?scale=${scale}&audit=tti-${tag}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForFunction(() => window.__AUDIT__ !== undefined, { timeout: 15000 });
  const bootAt = await page.evaluate(() => {
    const events = window.__AUDIT__.getEvents();
    const boot = events.find((event) => event.type === 'boot_ready');
    return boot?.bootAt ?? null;
  });
  await browser.close();
  return performance.now() - started > 0 && bootAt !== null ? bootAt : performance.now() - started;
}

function median(values) {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

export async function measureTti() {
  const profiles = [];
  const profileKeys = [
    ['tablet-weak', 'tablet'],
    ['tablet-weak', 'large'],
    ['normal', 'tablet'],
    ['normal', 'large'],
  ];
  const medians = {};
  for (const [networkId, viewportId] of profileKeys) {
    for (const scale of ['baseline', 'scale3']) {
      const samples = [];
      for (let repeat = 0; repeat < REPEATS; repeat += 1) {
        samples.push(await measureOnce({ scale, networkId, viewportId, tag: `${scale}-${repeat}` }));
      }
      medians[`${scale}|${networkId}|${viewportId}`] = round(median(samples));
    }
  }

  for (const [networkId, viewportId] of profileKeys) {
    const key = `${networkId}|${viewportId}`;
    const baselineMedian = medians[`baseline|${key}`];
    const scale3Median = medians[`scale3|${key}`];
    profiles.push({
      profile: key,
      baselineMedian: round(baselineMedian),
      scale3Median: round(scale3Median),
      ratio: round(scale3Median / baselineMedian),
    });
  }

  const baselineAll = profileKeys.map(([networkId, viewportId]) => medians[`baseline|${networkId}|${viewportId}`]);
  const scale3All = profileKeys.map(([networkId, viewportId]) => medians[`scale3|${networkId}|${viewportId}`]);
  const overall = {
    baselineMedian: round(median(baselineAll)),
    scale3Median: round(median(scale3All)),
    ratio: round(median(scale3All) / median(baselineAll)),
  };
  const worstProfileRatio = Math.max(...profiles.map((profile) => profile.ratio));
  return {
    profiles: medians,
    repeats: REPEATS,
    scaleRatio: {
      profiles,
      overall,
      worstProfileRatio,
      ttiLimit: 1.6,
      pass: worstProfileRatio <= 1.6,
    },
  };
}

function round(value) {
  return Math.round(value * 10000) / 10000;
}

export { scenarioId };
