import { expect, test, type Page } from '@playwright/test';
import type { ChildProcess } from 'node:child_process';
import { BASE_URL, startStaticServer, stopServer, waitForServer } from './fixtures';

let server: ChildProcess;

test.beforeAll(async () => {
  server = startStaticServer();
  await waitForServer();
});

test.afterAll(async () => {
  await stopServer(server);
});

const openApp = async (page: Page): Promise<void> => {
  await page.goto(`${BASE_URL}/index.html`);
  await page.waitForSelector('.catalog, .room');
};

test('检索过滤可用', async ({ page }) => {
  await openApp(page);
  const before = await page.locator('.card').count();
  await page.fill('input[type="search"]', '机要');
  const after = await page.locator('.card').count();
  expect(after).toBeGreaterThan(0);
  expect(after).toBeLessThan(before);
});

test('目录展开/收起可用', async ({ page }) => {
  await openApp(page);
  const firstToggle = page.locator('.toggle').first();
  const firstCatalog = page.locator('.catalog').first();
  await firstToggle.click();
  await expect(firstCatalog).toBeHidden();
  await firstToggle.click();
  await expect(firstCatalog).toBeVisible();
});

test('站内锚点跳转可用且不产生外联', async ({ page }) => {
  const outbound: string[] = [];
  page.on('request', (req) => {
    if (!req.url().startsWith(BASE_URL)) outbound.push(req.url());
  });
  await openApp(page);
  await page.locator('.jump-link').first().click();
  await page.waitForFunction(() => window.location.hash.startsWith('#room-'));
  const targetId = (page.url().split('#')[1] || '');
  await expect(page.locator(`#${targetId}`)).toBeVisible();
  expect(outbound).toHaveLength(0);
});

test('表格与列表富文本结构在产物中保留', async ({ page }) => {
  await openApp(page);
  await page.fill('input[type="search"]', '多层表格');
  await expect(page.locator('.card table table')).toBeAttached();
  await page.fill('input[type="search"]', '嵌套无序列表');
  await expect(page.locator('.card ul li ul')).toBeAttached();
});
