import { defineConfig } from '@playwright/test';
import {
  CHROMIUM_EXECUTABLE,
  CHROME_LAUNCH_ARGS,
  E2E_PORT,
  browserLaunchEnv,
} from './src/core/browser-config';

export default defineConfig({
  testDir: './tests/e2e',
  timeout: 90_000,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [
    ['list'],
    ['json', { outputFile: 'artifacts/playwright-report.json' }],
  ],
  use: {
    baseURL: `http://127.0.0.1:${E2E_PORT}`,
    viewport: { width: 1440, height: 1000 },
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
    actionTimeout: 15_000,
    launchOptions: {
      executablePath: CHROMIUM_EXECUTABLE,
      args: CHROME_LAUNCH_ARGS,
      env: browserLaunchEnv(),
    },
  },
  webServer: {
    command: 'npm run build && node scripts/serve.mjs',
    url: `http://127.0.0.1:${E2E_PORT}/__health`,
    env: { ...process.env, PORT: String(E2E_PORT) },
    timeout: 180_000,
    reuseExistingServer: true,
  },
});
