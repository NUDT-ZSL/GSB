import { spawn, type ChildProcess } from "node:child_process";
import { existsSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import { chromium, type Browser, type BrowserContext, type Page } from "playwright";
import { ROOT, waitForUrl } from "./util.js";

export const PREVIEW_BASE = "http://127.0.0.1:4173";

export function findChromiumExecutable(): string | undefined {
  const roots = [
    process.env.PLAYWRIGHT_BROWSERS_PATH,
    resolve(
      process.env.FEEDBACK_GATEWAY_HOME ?? "/home/liang",
      ".cache/ms-playwright",
    ),
    "/home/liang/.cache/ms-playwright",
    resolve(process.env.HOME ?? "", ".cache/ms-playwright"),
  ].filter((candidate): candidate is string => Boolean(candidate));
  for (const root of roots) {
    if (!existsSync(root)) {
      continue;
    }
    for (const directory of readdirSync(root).sort().reverse()) {
      if (!directory.startsWith("chromium-")) {
        continue;
      }
      const executable = resolve(root, directory, "chrome-linux64/chrome");
      if (existsSync(executable)) {
        return executable;
      }
    }
  }
  return undefined;
}

export function ensureChromiumLibraries(): string {
  const libraryPath = resolve(
    ROOT,
    "runtime/chromium-libs/usr/lib/x86_64-linux-gnu",
  );
  if (existsSync(libraryPath)) {
    process.env.LD_LIBRARY_PATH = [
      libraryPath,
      process.env.LD_LIBRARY_PATH,
    ]
      .filter(Boolean)
      .join(":");
  }
  return libraryPath;
}

export async function launchChromium(): Promise<{
  browser: Browser;
  executablePath: string;
  librariesPath: string;
}> {
  ensureChromiumLibraries();
  const executablePath = findChromiumExecutable();
  const librariesPath = resolve(
    ROOT,
    "runtime/chromium-libs/usr/lib/x86_64-linux-gnu",
  );
  const browser = await chromium.launch({
    headless: true,
    chromiumSandbox: false,
    ...(executablePath ? { executablePath } : {}),
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  return {
    browser,
    executablePath: executablePath ?? "playwright-default",
    librariesPath,
  };
}

export async function newAuditContext(
  browser: Browser,
  viewport = { width: 1280, height: 900 },
): Promise<BrowserContext> {
  return browser.newContext({
    viewport,
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    serviceWorkers: "block",
    bypassCSP: false,
  });
}

export async function clearBrowserCache(
  context: BrowserContext,
  page: Page,
): Promise<void> {
  const cdp = await context.newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.clearBrowserCache");
}

export interface PreviewServer {
  baseUrl: string;
  child: ChildProcess | null;
  close: () => Promise<void>;
  output: () => string;
}

export async function ensurePreviewServer(): Promise<PreviewServer> {
  if (await waitForUrl(`${PREVIEW_BASE}/index.html`, 2_000)) {
    return {
      baseUrl: PREVIEW_BASE,
      child: null,
      close: async () => undefined,
      output: () => "",
    };
  }
  const viteBinary = resolve(ROOT, "node_modules/.bin/vite");
  if (!existsSync(viteBinary)) {
    throw new Error("vite is not installed; run npm install");
  }
  const child = spawn(
    viteBinary,
    ["preview", "--config", "vite.config.ts"],
    {
      cwd: ROOT,
      stdio: ["ignore", "pipe", "pipe"],
      env: { ...process.env, NO_PROXY: "127.0.0.1,localhost" },
    },
  );
  let output = "";
  child.stdout?.on("data", (chunk) => {
    output += String(chunk);
  });
  child.stderr?.on("data", (chunk) => {
    output += String(chunk);
  });
  const ready = await waitForUrl(`${PREVIEW_BASE}/index.html`, 20_000);
  if (!ready) {
    child.kill("SIGTERM");
    throw new Error(`vite preview did not become ready:\n${output}`);
  }
  return {
    baseUrl: PREVIEW_BASE,
    child,
    close: async () => {
      if (child.exitCode === null) {
        child.kill("SIGTERM");
        await new Promise((resolvePromise) =>
          setTimeout(resolvePromise, 500),
        );
        if (child.exitCode === null) {
          child.kill("SIGKILL");
        }
      }
    },
    output: () => output,
  };
}
