import { expect, test } from '@playwright/test';
import type { ChildProcess } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { join } from 'node:path';
import { BASE_URL, DIST, readBuildManifest, startStaticServer, stopServer, waitForServer } from './fixtures';

let server: ChildProcess;

test.beforeAll(async () => {
  server = startStaticServer();
  await waitForServer();
});

test.afterAll(async () => {
  await stopServer(server);
});

test('浏览器托管页面与当前构建产物指纹一致', async ({ page }) => {
  const manifest = readBuildManifest();
  const entry = Object.values(manifest).find((chunk) =>
    (chunk as { src?: string }).src?.includes('audit.html')) as { file: string } | undefined;
  expect(entry).toBeTruthy();

  const localJs = readFileSync(join(DIST, entry!.file));
  const localHash = createHash('sha256').update(localJs).digest('hex');

  await page.goto(`${BASE_URL}/audit.html`, { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => Boolean((window as unknown as { __archiveAudit?: unknown }).__archiveAudit));
  const browserInfo = await page.evaluate(async () => {
    const audit = (window as unknown as {
      __archiveAudit: { buildId: string };
    }).__archiveAudit;
    const scripts = Array.from(document.querySelectorAll('script[src]')).map((s) => s.getAttribute('src'));
    const auditSrc = scripts.find((src) => src?.includes('audit'))!;
    const res = await fetch(auditSrc);
    const buffer = new Uint8Array(await res.arrayBuffer());
    const hashBuffer = await crypto.subtle.digest('SHA-256', buffer);
    const hash = Array.from(new Uint8Array(hashBuffer)).map((b) => b.toString(16).padStart(2, '0')).join('');
    return { buildId: audit.buildId, auditSrc, hash };
  });

  expect(browserInfo.hash).toBe(localHash);
  const pkg = JSON.parse(readFileSync(join(process.cwd(), 'package.json'), 'utf8'));
  expect(browserInfo.buildId).toBe(`${pkg.name}@${pkg.version}`);
});
