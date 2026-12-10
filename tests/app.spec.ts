import { expect, test, type Page } from '@playwright/test';

interface Snapshot {
  route: 'catalog' | 'detail';
  filters: { material: string; spec: string };
  visibleIds: string[];
  scrollY: number;
  cumulativeLayoutShift: number;
  restoredSamplesMs: number[];
  currentNavigation: {
    repeatedBytes: number;
    totalBytes: number;
    repeatedRatio: number;
    firstReadableFrameMs: number | null;
  } | null;
  detail: {
    stock: string | null;
    trustState: string | null;
    trustVerified: boolean;
    decision: 'accept' | 'reject' | null;
    availability: string;
    chunkState: string | null;
  } | null;
  cache: { entries: number; images: number };
}

declare global {
  interface Window {
    __GSB__: {
      snapshot(): Snapshot;
      openMaterial(id: string): void;
      showCatalog(): void;
      setFilters(material: string, spec: string): void;
      resetMetrics(): void;
    };
    __SPA_MARKER__?: string;
  }
}

async function snapshot(page: Page): Promise<Snapshot> {
  return page.evaluate(() => window.__GSB__.snapshot());
}

async function openCatalog(page: Page): Promise<void> {
  await page.goto('/');
  await expect(page.locator('.material-card:visible')).toHaveCount(42);
}

async function resetServer(page: Page): Promise<void> {
  const response = await page.request.post('/__control/reset');
  expect(response.ok()).toBeTruthy();
  const clear = await page.request.delete('/__control/failure');
  expect(clear.ok()).toBeTruthy();
}

test.describe('reuse catalog acceptance', () => {
  test.beforeEach(async ({ page }) => {
    await resetServer(page);
    await openCatalog(page);
  });

  test.afterEach(async ({ page }) => {
    await resetServer(page);
  });

  test('filters retain empty and single-result combinations', async ({ page }) => {
    await page.locator('[data-filter-material="glass"]').click();
    await expect(page.locator('.material-card:visible')).toHaveCount(7);

    await page.locator('[data-filter-spec="1000×2000×6"]').click();
    await expect(page.locator('.material-card:visible')).toHaveCount(1);
    await expect(page.locator('.material-card:visible')).toHaveAttribute('data-material-id', 'm22');
    await expect(page.locator('#result-count')).toHaveText('1 条');

    await page.locator('[data-filter-spec="200×100×40"]').click();
    await expect(page.locator('.material-card:visible')).toHaveCount(0);
    await expect(page.locator('#empty-state')).toBeVisible();
    await expect(page.locator('#result-count')).toHaveText('0 条');

    const emptyState = await snapshot(page);
    expect(emptyState.filters).toEqual({ material: 'glass', spec: '200×100×40' });

    await page.locator('[data-filter-spec="1000×2000×6"]').click();
    await expect(page.locator('.material-card:visible')).toHaveCount(1);
    await expect(page.locator('.material-card:visible [data-field="name"]')).toHaveText('中空玻璃单元');
  });

  test('round trip keeps filters, scroll and list order without duplicate chunk transfer', async ({ page }) => {
    await page.locator('[data-filter-material="wood"]').click();
    await page.locator('.material-card[data-material-id="m14"]').scrollIntoViewIfNeeded();
    await page.waitForTimeout(80);
    const before = await snapshot(page);
    expect(before.visibleIds).toEqual(['m08', 'm09', 'm10', 'm11', 'm12', 'm13', 'm14']);
    expect(before.scrollY).toBeGreaterThan(0);

    await page.locator('.material-card[data-material-id="m14"]').click();
    await expect(page.locator('[data-testid="detail-name"]')).toHaveText('竹胶模板');
    await expect.poll(async () => (await snapshot(page)).detail?.availability).toBe('ready');
    await expect(page.locator('[data-testid="trust-title"]')).toContainText(/已核验/);

    await page.goBack();
    await expect.poll(async () => (await snapshot(page)).route).toBe('catalog');
    await page.waitForFunction(() => window.__GSB__.snapshot().currentNavigation?.firstReadableFrameMs !== null);
    const after = await snapshot(page);
    expect(after.filters).toEqual(before.filters);
    expect(after.visibleIds).toEqual(before.visibleIds);
    expect(Math.abs(after.scrollY - before.scrollY)).toBeLessThanOrEqual(1);
    expect(after.cumulativeLayoutShift).toBeLessThanOrEqual(0.1);
    expect(after.currentNavigation?.firstReadableFrameMs ?? 999).toBeLessThanOrEqual(300);

    const materialBodyBytes: number[] = [];
    const onResponse = async (response: import('@playwright/test').Response): Promise<void> => {
      if (
        response.request().method() === 'GET' &&
        /\/data\/materials\/m14\.json/.test(response.url())
      ) {
        try {
          materialBodyBytes.push((await response.body()).byteLength);
        } catch {
          materialBodyBytes.push(0);
        }
      }
    };
    page.on('response', onResponse);
    await page.locator('.material-card[data-material-id="m14"]').click();
    await expect.poll(async () => (await snapshot(page)).detail?.availability).toBe('ready');
    await page.waitForTimeout(100);
    page.off('response', onResponse);
    expect(materialBodyBytes.reduce((sum, bytes) => sum + bytes, 0)).toBe(0);
    const repeated = await snapshot(page);
    expect(repeated.detail?.chunkState).toBe('reuse');
    expect(repeated.currentNavigation?.repeatedRatio ?? 0).toBeLessThanOrEqual(0.15);
  });

  test('returns a readable list frame under the 95th percentile target', async ({ page }) => {
    await page.locator('[data-filter-material="glass"]').click();
    const samples: number[] = [];
    for (const id of ['m22', 'm23', 'm24', 'm25', 'm26', 'm27', 'm28', 'm22', 'm23', 'm24']) {
      await page.locator(`.material-card[data-material-id="${id}"]`).scrollIntoViewIfNeeded();
      const before = await snapshot(page);
      await page.locator(`.material-card[data-material-id="${id}"]`).click();
      await expect.poll(async () => (await snapshot(page)).detail?.availability).toBe('ready');
      await page.goBack();
      await expect.poll(async () => (await snapshot(page)).route).toBe('catalog');
      await page.waitForTimeout(50);
      const after = await snapshot(page);
      expect(after.visibleIds).toEqual(before.visibleIds);
      expect(after.filters).toEqual(before.filters);
      expect(Math.abs(after.scrollY - before.scrollY)).toBeLessThanOrEqual(1);
      if (after.currentNavigation?.firstReadableFrameMs !== null) {
        samples.push(after.currentNavigation?.firstReadableFrameMs ?? 0);
      }
    }
    samples.sort((a, b) => a - b);
    const p95 = samples[Math.ceil(samples.length * 0.95) - 1];
    expect(p95).toBeLessThanOrEqual(300);
    expect((await snapshot(page)).cumulativeLayoutShift).toBeLessThanOrEqual(0.1);
  });

  test('reuses the persisted route chunk after a full page reload', async ({ page }) => {
    await page.locator('.material-card[data-material-id="m20"]').click();
    await expect.poll(async () => (await snapshot(page)).detail?.availability).toBe('ready');
    await page.goBack();
    await expect.poll(async () => (await snapshot(page)).route).toBe('catalog');

    await page.reload();
    await expect(page.locator('.material-card:visible')).toHaveCount(42);
    const materialBodyBytes: number[] = [];
    page.on('response', async (response) => {
      if (
        response.request().method() === 'GET' &&
        /\/data\/materials\/m20\.json/.test(response.url())
      ) {
        materialBodyBytes.push((await response.body()).byteLength);
      }
    });
    await page.locator('.material-card[data-material-id="m20"]').click();
    await expect.poll(async () => (await snapshot(page)).detail?.availability).toBe('ready');
    expect(materialBodyBytes.reduce((sum, bytes) => sum + bytes, 0)).toBe(0);
    expect((await snapshot(page)).detail?.chunkState).toBe('reuse');
    await expect(page.locator('[data-testid="trust-title"]')).toContainText('本地复用');
  });

  test('shows a newly replaced version and preserves catalog context', async ({ page }) => {
    await page.locator('[data-filter-material="concrete"]').click();
    await page.locator('.material-card[data-material-id="m20"]').scrollIntoViewIfNeeded();
    const before = await snapshot(page);

    await page.locator('.material-card[data-material-id="m20"]').click();
    await expect.poll(async () => (await snapshot(page)).detail?.availability).toBe('ready');
    await page.goBack();
    await expect.poll(async () => (await snapshot(page)).route).toBe('catalog');

    const detailResponse = await page.request.get('/data/materials/m20.json');
    const detail = await detailResponse.json();
    detail.stock = 73;
    detail.stockNote = '现场复核后的新库存';
    const update = await page.request.put('/__control/materials/m20', { data: detail });
    expect(update.ok()).toBeTruthy();

    await page.evaluate(() => {
      window.__SPA_MARKER__ = 'same-document';
    });
    await page.locator('.material-card[data-material-id="m20"]').click();
    await expect.poll(async () => (await snapshot(page)).detail?.availability).toBe('ready');
    await expect(page.locator('[data-testid="detail-stock"]')).toHaveText('73');
    await expect(page.locator('[data-testid="trust-title"]')).toContainText('本次新取得');
    expect(await page.evaluate(() => window.__SPA_MARKER__)).toBe('same-document');

    await page.goBack();
    await expect.poll(async () => (await snapshot(page)).route).toBe('catalog');
    const after = await snapshot(page);
    expect(after.filters).toEqual(before.filters);
    expect(after.visibleIds).toEqual(before.visibleIds);
    expect(Math.abs(after.scrollY - before.scrollY)).toBeLessThanOrEqual(1);
    await expect(page.locator('.material-card[data-material-id="m20"] [data-field="stock"]')).toHaveText('73');
  });

  test('keeps the catalog usable when one route chunk fails', async ({ page }) => {
    const failure = await page.request.post('/__control/failure', {
      data: { path: '/data/materials/m23.json', status: 503, times: 3 },
    });
    expect(failure.ok()).toBeTruthy();

    await page.locator('.material-card[data-material-id="m23"]').scrollIntoViewIfNeeded();
    const before = await snapshot(page);
    await page.locator('.material-card[data-material-id="m23"]').click();
    await expect.poll(async () => (await snapshot(page)).detail?.availability, { timeout: 15_000 }).toBe('missing');
    await expect(page.locator('[data-testid="trust-title"]')).toHaveText('资料暂不可用');
    await expect(page.locator('[data-testid="detail-stock"]')).toHaveText('—');
    await expect(page.locator('[data-testid="detail-spec"]')).toHaveText('待核验');

    await page.goBack();
    await expect.poll(async () => (await snapshot(page)).route).toBe('catalog');
    const after = await snapshot(page);
    expect(after.visibleIds).toEqual(before.visibleIds);
    expect(Math.abs(after.scrollY - before.scrollY)).toBeLessThanOrEqual(1);
    await expect(page.locator('.material-card[data-material-id="m23"]')).toHaveAttribute('data-resource-state', 'missing');
    await expect(page.locator('.material-card[data-material-id="m23"] [data-field="stock"]')).toHaveText('—');

    await page.locator('[data-filter-material="wood"]').click();
    await expect(page.locator('.material-card:visible')).toHaveCount(7);
    expect((await snapshot(page)).cumulativeLayoutShift).toBeLessThanOrEqual(0.1);
  });

  test('lets the user accept a verified reading', async ({ page }) => {
    await page.locator('.material-card[data-material-id="m01"]').click();
    await expect.poll(async () => (await snapshot(page)).detail?.trustVerified).toBe(true);
    const accept = page.locator('[data-trust-decision="accept"]');
    await expect(accept).toBeEnabled();
    await accept.click();
    await expect(page.locator('[data-trust-decision-note]')).toContainText('已由你采信');
    expect((await snapshot(page)).detail?.decision).toBe('accept');
    await page.goBack();
    await expect.poll(async () => (await snapshot(page)).route).toBe('catalog');
    await page.locator('.material-card[data-material-id="m01"]').click();
    await expect.poll(async () => (await snapshot(page)).detail?.trustVerified).toBe(true);
    expect((await snapshot(page)).detail?.decision).toBeNull();
  });

  test('bounds route cache and JavaScript heap across repeated comparisons', async ({ page, context }) => {
    const cdp = await context.newCDPSession(page);
    await cdp.send('Performance.enable');
    const heap = async (): Promise<number> => {
      const metrics = await cdp.send('Performance.getMetrics');
      return metrics.metrics.find((metric) => metric.name === 'JSHeapUsedSize')?.value ?? 0;
    };

    await page.locator('.material-card[data-material-id="m01"]').click();
    await expect.poll(async () => (await snapshot(page)).detail?.availability).toBe('ready');
    await page.goBack();
    await expect.poll(async () => (await snapshot(page)).route).toBe('catalog');

    let peak = await heap();
    for (let index = 1; index <= 12; index += 1) {
      const id = `m${String(index).padStart(2, '0')}`;
      await page.locator(`.material-card[data-material-id="${id}"]`).scrollIntoViewIfNeeded();
      await page.locator(`.material-card[data-material-id="${id}"]`).click();
      await expect.poll(async () => (await snapshot(page)).detail?.availability).toBe('ready');
      peak = Math.max(peak, await heap());
      await page.goBack();
      await expect.poll(async () => (await snapshot(page)).route).toBe('catalog');
    }
    const final = await snapshot(page);
    expect(final.cache.entries).toBeLessThanOrEqual(8);
    expect(peak).toBeLessThan(256 * 1024 * 1024);
  });
});
