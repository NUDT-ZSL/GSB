import { expect, test, type Page } from '@playwright/test';
import type { ChildProcess } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { BASE_URL, startStaticServer, stopServer, waitForServer } from './fixtures';

let server: ChildProcess;

test.beforeAll(async () => {
  server = startStaticServer();
  await waitForServer();
});

test.afterAll(async () => {
  await stopServer(server);
});

type NetworkProfile = 'normal' | 'restricted';

const emulate = async (page: Page, profile: NetworkProfile): Promise<void> => {
  const client = await page.context().newCDPSession(page);
  if (profile === 'normal') {
    await client.send('Network.enable');
    return;
  }
  await client.send('Network.enable');
  await client.send('Network.emulateNetworkConditions', {
    offline: false,
    latency: 350,
    downloadThroughput: Math.round((1.6 * 1_000_000) / 8),
    uploadThroughput: Math.round((0.6 * 1_000_000) / 8),
  });
};

const measureFirstReadable = async (page: Page, profile: NetworkProfile): Promise<number> => {
  await emulate(page, profile);
  const started = Date.now();
  await page.goto(`${BASE_URL}/index.html`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('.card, .room', { timeout: 10_000 });
  await page.evaluate(() => {
    performance.getEntriesByName('archive:first-readable').length;
  });
  return Date.now() - started;
};

test('常规网络首屏可读时刻不超过 2.0 秒（严格档）', async ({ page }) => {
  const ms = await measureFirstReadable(page, 'normal');
  expect(ms).toBeLessThan(2000);
  return ms;
});

test('受限网络首屏可读时刻不超过 4.5 秒（严格档）', async ({ page }) => {
  const ms = await measureFirstReadable(page, 'restricted');
  expect(ms).toBeLessThan(4500);
  return ms;
});

test('单片段处理时延 p95 ≤ 80ms 且最大值 ≤ 400ms', async ({ page }) => {
  await page.goto(`${BASE_URL}/audit.html`);
  await page.waitForFunction(() => Boolean((window as unknown as { __archiveAudit?: unknown }).__archiveAudit));
  const stats = await page.evaluate(() => {
    const audit = (window as unknown as {
      __archiveAudit: { snippets: Array<{ id: string }>; sanitizeOnce: (id: string) => { durationMs: number } };
    }).__archiveAudit;
    const durations: number[] = [];
    for (let round = 0; round < 6; round += 1) {
      for (const snippet of audit.snippets) durations.push(audit.sanitizeOnce(snippet.id).durationMs);
    }
    durations.sort((a, b) => a - b);
    const p95 = durations[Math.ceil(durations.length * 0.95) - 1]!;
    return { p95, max: durations[durations.length - 1]!, samples: durations.length, durations };
  });
  expect(stats.p95).toBeLessThan(80);
  expect(stats.max).toBeLessThan(400);

  const normalMs = await measureFirstReadable(await page.context().newPage(), 'normal');
  const restrictedMs = await measureFirstReadable(await page.context().newPage(), 'restricted');
  mkdirSync(join(process.cwd(), 'artifacts'), { recursive: true });
  writeFileSync(
    join(process.cwd(), 'artifacts', 'performance-chromium.json'),
    `${JSON.stringify({
      measuredIn: 'real-chromium',
      firstReadable: { normalMs, restrictedMs, thresholds: { normalMs: 2000, restrictedMs: 4500 } },
      sanitize: { p95Ms: stats.p95, maxMs: stats.max, samples: stats.samples, thresholds: { p95Ms: 80, maxMs: 400 } },
    }, null, 2)}\n`,
    'utf8',
  );
});
