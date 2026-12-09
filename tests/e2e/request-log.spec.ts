import { expect, test, type Page } from '@playwright/test';
import type { ChildProcess } from 'node:child_process';
import { copyFileSync } from 'node:fs';
import { join } from 'node:path';
import {
  BASE_URL,
  PORT,
  REQUEST_LOG,
  attachObservers,
  readRequestLog,
  startStaticServer,
  stopServer,
  waitForServer,
} from './fixtures';

let server: ChildProcess;

test.beforeAll(async () => {
  server = startStaticServer();
  await waitForServer();
});

test.afterAll(async () => {
  await stopServer(server);
});

test('静态服务请求日志覆盖四路径且全部同源、零外联', async ({ page }) => {
  await attachObservers(page);
  const outbound: string[] = [];
  page.on('request', (req) => {
    const host = new URL(req.url()).host;
    if (host !== `127.0.0.1:${PORT}`) outbound.push(req.url());
  });

  await page.goto(`${BASE_URL}/audit.html`, { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => Boolean((window as unknown as { __archiveAudit?: unknown }).__archiveAudit));

  const ids: string[] = await page.evaluate(() =>
    (window as unknown as { __archiveAudit: { snippets: Array<{ id: string }> } }).__archiveAudit.snippets.map((s) => s.id));
  const contexts = ['editor', 'attribute', 'text', 'export'] as const;
  for (const id of ids) {
    for (const context of contexts) {
      await page.evaluate(
        ({ sid, ctx }) =>
          (window as unknown as { __archiveAudit: { renderOne: (a: string, b: string) => unknown } }).__archiveAudit.renderOne(sid, ctx),
        { sid: id, ctx: context },
      );
    }
  }
  await page.waitForTimeout(200);

  const logs = readRequestLog();
  expect(logs.length).toBeGreaterThan(0);
  const hosts = new Set(logs.map((l) => l.host));
  expect([...hosts]).toEqual([`127.0.0.1:${PORT}`]);
  expect(logs.every((l) => l.path.startsWith('/'))).toBe(true);
  expect(outbound).toHaveLength(0);

  copyFileSync(REQUEST_LOG, join(process.cwd(), 'artifacts', 'request-log.sample.ndjson'));
});
