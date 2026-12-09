import { expect, test, type Page, type BrowserContext } from '@playwright/test';
import type { ChildProcess } from 'node:child_process';
import {
  BASE_URL,
  PORT,
  attachObservers,
  readRequestLog,
  startStaticServer,
  stopServer,
  waitForServer,
} from './fixtures';

let server: ChildProcess;
const outboundUrls: string[] = [];

test.beforeAll(async () => {
  server = startStaticServer();
  await waitForServer();
});

test.afterAll(async () => {
  await stopServer(server);
});

const openAudit = async (page: Page): Promise<void> => {
  await attachObservers(page);
  page.on('request', (req) => {
    const url = new URL(req.url());
    if (url.host !== `127.0.0.1:${PORT}`) outboundUrls.push(req.url());
  });
  await page.goto(`${BASE_URL}/audit.html`);
  await page.waitForFunction(() => Boolean((window as unknown as { __archiveAudit?: unknown }).__archiveAudit));
};

test('四条路径下零脚本执行、零外联请求', async ({ page }) => {
  await openAudit(page);
  const ids: string[] = await page.evaluate(() =>
    (window as unknown as { __archiveAudit: { snippets: Array<{ id: string }> } }).__archiveAudit.snippets.map((s) => s.id));
  const contexts = ['editor', 'attribute', 'text', 'export'] as const;

  for (const id of ids) {
    for (const context of contexts) {
      const result = await page.evaluate(
        ({ sid, ctx }) =>
          (window as unknown as { __archiveAudit: { renderOne: (a: string, b: string) => { safeHtml: string } } })
            .__archiveAudit.renderOne(sid, ctx),
        { sid: id, ctx: context },
      );
      expect(result.safeHtml, `${id}@${context} 输出含危险标记`).not.toMatch(/<script|on\w+=|javascript:|vbscript:|<iframe|<svg/i);
    }
  }

  await page.waitForTimeout(300);
  const runtimeEvents = await page.evaluate(() =>
    (window as unknown as { __archiveAudit: { runtimeEvents: () => unknown[] } }).__archiveAudit.runtimeEvents());
  expect(runtimeEvents, `运行时事件: ${JSON.stringify(runtimeEvents)}`).toHaveLength(0);
  expect(outboundUrls, `浏览器侧外联: ${JSON.stringify(outboundUrls)}`).toHaveLength(0);

  const serverLogs = readRequestLog();
  const externalHits = serverLogs.filter((entry) => {
    const host = String(entry.host || '');
    return !host.startsWith('127.0.0.1') && !host.startsWith('localhost');
  });
  expect(externalHits, `静态服务外联日志: ${JSON.stringify(externalHits)}`).toHaveLength(0);
});

test('全量批处理在真实 Chromium 中同样零执行零外联', async ({ page }) => {
  await openAudit(page);
  await page.evaluate(() => {
    const audit = (window as unknown as {
      __archiveAudit: { snippets: Array<{ id: string }>; run: (ids: string[], delay: number) => Promise<unknown> };
    }).__archiveAudit;
    return audit.run(audit.snippets.map((s) => s.id), 0);
  });
  await page.waitForTimeout(300);
  const runtimeEvents = await page.evaluate(() =>
    (window as unknown as { __archiveAudit: { runtimeEvents: () => unknown[] } }).__archiveAudit.runtimeEvents());
  expect(runtimeEvents).toHaveLength(0);
});
