import { dirname, resolve } from 'node:path';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { startStaticServer } from './staticServer';
import { launchAuditBrowser } from './browserLaunch';
import { SITE_ORIGIN } from '../src/core/policy';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');

async function main(): Promise<void> {
  const corpus = JSON.parse(readFileSync(resolve(ROOT, 'data/corpus-triple.json'), 'utf-8'));
  const server = await startStaticServer(resolve(ROOT, 'dist'));
  const browser = await launchAuditBrowser();
  const page = await browser.newPage();
  await page.goto(`${SITE_ORIGIN}/index.html`);

  const outcome = await page.evaluate((fragments) => {
    const runner = (window as any).__runBatch;
    const { reports } = runner(fragments);
    const forbiddenToken = /javascript|vbscript|data:|expression|onload|onerror|evil-tracker/i;
    const violations: Array<{ id: string; sanitized: string }> = [];
    for (const report of reports) {
      const sanitized = report.audit.sanitized as string;
      if (forbiddenToken.test(sanitized)) violations.push({ id: report.id, sanitized });
      if (report.audit.verdict === 'pass') {
        const urls = sanitized.match(/https?:\/\/[^"')\s]+/g) ?? [];
        for (const url of urls) {
          const host = new URL(url).host;
          if (!['127.0.0.1:5179', 'image-cdn.example.com', 'files.example.com'].includes(host)) {
            violations.push({ id: report.id, sanitized: url });
          }
        }
      }
    }
    return { total: reports.length, violations };
  }, corpus.fragments);

  console.log(`对抗校验 ${outcome.total} 片段，净化后危险残留 = ${outcome.violations.length}`);
  if (outcome.violations.length > 0) {
    console.log(JSON.stringify(outcome.violations.slice(0, 5), null, 1));
    process.exitCode = 1;
  }
  await browser.close();
  await server.close();
}

main();
