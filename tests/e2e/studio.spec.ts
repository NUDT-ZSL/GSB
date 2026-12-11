import { expect, test } from '@playwright/test';

const ORIGIN = 'http://127.0.0.1:43210';

test.describe('漫画合稿台真实浏览器契约', () => {
  test('基准 300 卡片、裁定计数、类目与零授权外连接', async ({ page }) => {
    const unauthorized: string[] = [];
    page.on('request', (request) => {
      const url = new URL(request.url());
      if (url.origin !== ORIGIN && url.origin !== 'http://localhost:43210') {
        unauthorized.push(request.url());
      }
    });

    await page.goto('/');
    await page.waitForSelector('html[data-ready="true"]', { timeout: 15_000 });

    await expect(page.locator('.card[data-card-id]')).toHaveCount(300);
    await expect(page.locator('.card.card-accepted')).toHaveCount(228);
    await expect(page.locator('.card.card-blocked')).toHaveCount(72);
    await expect(page.locator('.category-row')).toHaveCount(13);
    expect(unauthorized).toEqual([]);

    const emphasisStyle = await page
      .locator('[data-mark="emphasis"]')
      .first()
      .evaluate((node) => getComputedStyle(node).textEmphasisStyle);
    expect(emphasisStyle).toContain('dot');

    await expect(page.locator('[data-mark="arrow"]').first()).toBeVisible();
    await expect(page.locator('[data-mark="ref"] img').first()).toHaveAttribute('src', /^\/ref\//);
    await expect(page.locator('.verdict-banner')).toHaveAttribute('data-verdict', 'RETURN_TO_ARTIST');
  });

  test('等价三形态 42 条全部采信且零类目', async ({ page }) => {
    await page.goto('/');
    await page.waitForSelector('html[data-ready="true"]');
    const result = await page.evaluate(async () => {
      const studio = window.__STUDIO__;
      if (!studio) throw new Error('studio api missing');
      const run = await studio.loadDataset('equiv-triples');
      return {
        total: run.report.total,
        accepted: run.report.accepted,
        blocked: run.report.blocked,
        categories: run.report.categories.length,
        verdict: run.report.editorialVerdict,
      };
    });
    expect(result).toEqual({ total: 42, accepted: 42, blocked: 0, categories: 0, verdict: 'PRINT_READY' });
  });

  test('600 条两档可在 500ms 内呈现且类目不超限', async ({ page }) => {
    await page.goto('/');
    await page.waitForSelector('html[data-ready="true"]');
    for (const id of ['corpus-ext-600', 'stress-600']) {
      const result = await page.evaluate(async (datasetId) => {
        const run = await window.__STUDIO__!.loadDataset(datasetId);
        return { total: run.report.total, categories: run.report.categories.length, presentMs: run.presentMs };
      }, id);
      expect(result.total).toBe(600);
      expect(result.categories).toBeLessThanOrEqual(20);
      expect(result.presentMs).toBeLessThan(500);
    }
  });

  test('类目编号 chip 可定位到对应卡片', async ({ page }) => {
    await page.goto('/');
    await page.waitForSelector('html[data-ready="true"]');
    const firstChip = page.locator('.id-chip').first();
    const targetId = (await firstChip.getAttribute('data-jump-id')) ?? '';
    await firstChip.click();
    await expect(page.locator(`.card[data-card-id="${targetId}"]`)).toBeVisible();
  });
});
