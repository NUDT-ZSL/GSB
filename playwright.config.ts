import { defineConfig, chromium } from '@playwright/test';
import { existsSync } from 'node:fs';

const PORT = 4181;

const EXTRA_LIB_DIR = '/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu';
const REAL_USER_HOME = '/home/liang';
const CJK_FONT_DIR = '/home/liang/.local/share/fonts';

function resolveLaunchOptions(): { executablePath?: string; env: Record<string, string> } {
  const env: Record<string, string> = Object.fromEntries(
    Object.entries(process.env).filter((entry): entry is [string, string] => typeof entry[1] === 'string'),
  );
  if (existsSync(EXTRA_LIB_DIR)) {
    env.LD_LIBRARY_PATH = [EXTRA_LIB_DIR, env.LD_LIBRARY_PATH].filter(Boolean).join(':');
  }
  // 代理运行环境会把 HOME 指向隔离 runtime-home，其中没有本机中文字体；
  // 浏览器进程改用真实用户主目录，使 fontconfig 能找到 Noto/WenQuanYi 中文字体。
  if (existsSync(CJK_FONT_DIR)) {
    env.HOME = REAL_USER_HOME;
  }
  const configured = chromium.executablePath();
  if (configured && existsSync(configured)) return { env };
  const fallback = '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';
  if (existsSync(fallback)) return { executablePath: fallback, env };
  return { env };
}

const launchOptions = resolveLaunchOptions();

export default defineConfig({
  testDir: './tests',
  testMatch: 'app.spec.ts',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list'], ['json', { outputFile: 'test-results/playwright-report.json' }]],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    viewport: { width: 1440, height: 900 },
    headless: true,
    actionTimeout: 15_000,
    launchOptions,
  },
  webServer: {
    command: 'node scripts/serve.mjs',
    url: `http://127.0.0.1:${PORT}/`,
    reuseExistingServer: true,
    timeout: 30_000,
  },
});
