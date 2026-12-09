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

type VerdictMap = Record<string, 'admit' | 'reject'>;

const openAudit = async (page: Page): Promise<void> => {
  await attachObservers(page);
  await page.goto(`${BASE_URL}/audit.html`);
  await page.waitForFunction(() => Boolean((window as unknown as { __archiveAudit?: unknown }).__archiveAudit));
};

const runOrder = async (page: Page, order: string[], delay: number): Promise<VerdictMap> =>
  page.evaluate(
    async ({ ids, ms }) => {
      const audit = (window as unknown as {
        __archiveAudit: { run: (ids: string[], delay: number) => Promise<Array<{ id: string; verdict: 'admit' | 'reject' }>> };
      }).__archiveAudit;
      const results = await audit.run(ids, ms);
      return Object.fromEntries(results.map((r) => [r.id, r.verdict]));
    },
    { ids: order, ms: delay },
  );

test('换序与到达时间改变后裁定零翻转（含对抗/合法交错）', async ({ page }) => {
  await openAudit(page);
  const ids: string[] = await page.evaluate(() =>
    (window as unknown as { __archiveAudit: { snippets: Array<{ id: string }> } }).__archiveAudit.snippets.map((s) => s.id));

  const reverse = [...ids].reverse();
  const interleaved = ids
    .map((id, idx) => [id, ids[ids.length - 1 - idx]!])
    .flat()
    .filter((id, idx, arr) => arr.indexOf(id) === idx);
  const shuffled = [...ids].sort((a, b) => (a.charCodeAt(2) + b.length) % 7 - 3 || a.localeCompare(b));

  const baseline = await runOrder(page, ids, 0);
  const trials: Array<[string, number, VerdictMap]> = [
    ['逆序', 0, await runOrder(page, reverse, 0)],
    ['交错', 0, await runOrder(page, interleaved, 0)],
    ['打乱', 0, await runOrder(page, shuffled, 0)],
    ['原序延迟', 25, await runOrder(page, ids, 25)],
    ['交错延迟', 40, await runOrder(page, interleaved, 40)],
  ];

  let flips = 0;
  for (const [name, , candidate] of trials) {
    for (const id of ids) {
      if (candidate[id] !== baseline[id]) {
        flips += 1;
        console.error(`翻转: ${id} 在「${name}」中 ${baseline[id]} -> ${candidate[id]}`);
      }
    }
  }
  expect(flips).toBe(0);

  const auditTrail = await page.evaluate(() =>
    (window as unknown as { __archiveAudit: { auditTrail: () => { cap: number; size: number } } }).__archiveAudit.auditTrail());
  expect(auditTrail.size).toBeLessThanOrEqual(auditTrail.cap);
  expect(auditTrail.cap).toBe(256);
});
