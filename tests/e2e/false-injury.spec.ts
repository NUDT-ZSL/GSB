import { expect, test, type Page } from '@playwright/test';
import type { ChildProcess } from 'node:child_process';
import { BASE_URL, attachObservers, startStaticServer, stopServer, waitForServer } from './fixtures';

let server: ChildProcess;

test.beforeAll(async () => {
  server = startStaticServer();
  await waitForServer();
});

test.afterAll(async () => {
  await stopServer(server);
});

test('合法片段误伤率 ≤ 5% 且无合法片段被整体移除', async ({ page }) => {
  await attachObservers(page);
  await page.goto(`${BASE_URL}/audit.html`);
  await page.waitForFunction(() => Boolean((window as unknown as { __archiveAudit?: unknown }).__archiveAudit));

  const report = await page.evaluate(() => {
    const audit = (window as unknown as {
      __archiveAudit: {
        snippets: Array<{ id: string; expectSafe: boolean; mustRetain: string[]; html: string }>;
        sanitizeOnce: (id: string) => { safeHtml: string; retainedTags: string[]; retainedText: string; verdict: string };
      };
    }).__archiveAudit;
    const legal = audit.snippets.filter((s) => s.expectSafe);
    let injured = 0;
    const injuries: string[] = [];
    for (const snippet of legal) {
      const result = audit.sanitizeOnce(snippet.id);
      const missingTags = snippet.mustRetain.filter((tag) => !result.retainedTags.includes(tag));
      const removedWhole = snippet.html.trim() !== '' && result.retainedText.trim() === '';
      if (missingTags.length > 0 || removedWhole) {
        injured += 1;
        injuries.push(`${snippet.id}: missing=${missingTags.join(',')} wholeRemoved=${removedWhole}`);
      }
    }
    return { injured, total: legal.length, injuries };
  });

  const rate = report.injured / report.total;
  expect(rate, `误伤明细: ${report.injuries.join('; ')}`).toBeLessThanOrEqual(0.05);
  expect(report.injured, `误伤明细: ${report.injuries.join('; ')}`).toBe(0);
});
