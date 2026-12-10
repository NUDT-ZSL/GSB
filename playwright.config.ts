import { existsSync } from "node:fs";
import { defineConfig } from "@playwright/test";

const customChrome = "/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome";
const customLibs = "/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu";
const executablePath = process.env.CHROME_PATH ?? (existsSync(customChrome) ? customChrome : undefined);
const browserEnv: Record<string, string> = {};
for (const [key, value] of Object.entries(process.env)) {
  if (value !== undefined) browserEnv[key] = value;
}
if (existsSync(customLibs)) {
  browserEnv.LD_LIBRARY_PATH = browserEnv.LD_LIBRARY_PATH
    ? `${customLibs}:${browserEnv.LD_LIBRARY_PATH}`
    : customLibs;
}

export default defineConfig({
  testDir: "./tests",
  testMatch: ["**/workbench.spec.ts"],
  fullyParallel: false,
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 8_000 },
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:4187",
    headless: true,
    launchOptions: {
      executablePath,
      args: ["--no-proxy-server", "--force-renderer-accessibility"],
      env: browserEnv,
    },
  },
  webServer: {
    command: "node scripts/serve.mjs --port=4187 --root=dist",
    url: "http://127.0.0.1:4187/__health",
    reuseExistingServer: true,
    timeout: 20_000,
  },
});
