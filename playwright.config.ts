import { defineConfig } from '@playwright/test';
import { existsSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';

const chromiumBinaryCandidates = [
  join(homedir(), '.cache/ms-playwright/chromium-1255/chrome-linux64/chrome'),
  join(homedir(), '.feedback/runtime-home/7a724dd6c9499240d7576ac6c0108628ba54fdfd9c3177b087ff99d3f0de3129/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome'),
];
const executablePath = chromiumBinaryCandidates.find((p) => existsSync(p));

const localLibDir = join(homedir(), '.local/chromium-libs/usr/lib/x86_64-linux-gnu');
if (existsSync(localLibDir)) {
  process.env.LD_LIBRARY_PATH = [localLibDir, process.env.LD_LIBRARY_PATH].filter(Boolean).join(':');
}

const upstreamProxy = process.env.HTTP_PROXY || process.env.http_proxy;
const proxy = upstreamProxy
  ? { server: upstreamProxy, bypass: '127.0.0.1,localhost,::1' }
  : undefined;

export default defineConfig({
  testDir: './tests/e2e',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list'], ['json', { outputFile: 'test-results/playwright-report.json' }]],
  use: {
    headless: true,
    ignoreHTTPSErrors: true,
    proxy,
    launchOptions: executablePath ? { executablePath } : {},
  },
});
