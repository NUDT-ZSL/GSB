import { spawn, execFileSync } from "node:child_process";
import { createServer as createNetServer } from "node:net";
import { get as httpGet } from "node:http";
import { existsSync, mkdirSync, readFileSync, readdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

export const projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
export const tmpDir = join(projectRoot, ".tmp");
mkdirSync(tmpDir, { recursive: true });
process.env.TMPDIR = tmpDir;

export const CHROME_PATH = process.env.CHROME_PATH ??
  "/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome";

export const VIEWPORTS = {
  tablet: { width: 1024, height: 768, label: "苗圃平板 1024×768" },
  tabletPortrait: { width: 820, height: 1180, label: "苗圃平板竖屏 820×1180" },
  desk: { width: 1920, height: 1080, label: "绘图桌 1920×1080" }
};

// 与同机同类真实浏览器验收一致的两档网络画像；另附更严格档用于余量探查。
export const LINKS = {
  normal: { latencyMs: 8, downloadBytesPerSecond: 4_000_000, uploadBytesPerSecond: 1_000_000, label: "常规" },
  restricted: { latencyMs: 150, downloadBytesPerSecond: 220_000, uploadBytesPerSecond: 90_000, label: "受限" },
  harsh: { latencyMs: 300, downloadBytesPerSecond: 96_000, uploadBytesPerSecond: 40_000, label: "严苛受限" }
};

export const LIMITS = {
  readyNormalP95Ms: 1700,
  readyRestrictedP95Ms: 3100,
  readyMaxMs: 4200,
  firstScreenBytesKiB: 400,
  firstScreenRequests: 24,
  firstScreenIconFontRequests: 12,
  dragP95Ms: 500,
  dragMaxMs: 1800,
  stallThresholdMs: 900,
  stallRatioMax: 0.05,
  clsMax: 0.02,
  movedRatioMax: 0.01,
  tripleReadyGrowthMax: 1.5,
  rendererPeakMiB: 448,
  perZoneResourceRequests: 8
};

export function browserEnvironment() {
  const fontHome = existsSync("/home/liang/.local/share/fonts") ? "/home/liang" : process.env.HOME;
  const libDir = "/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu";
  const ldLibraryPath = [libDir, process.env.LD_LIBRARY_PATH].filter(Boolean).join(":");
  return {
    ...process.env,
    HOME: fontHome,
    XDG_CACHE_HOME: `${fontHome}/.cache`,
    TMPDIR: tmpDir,
    LD_LIBRARY_PATH: ldLibraryPath
  };
}

export async function startServer(port = Number(process.env.ACCEPT_PORT ?? 46120)) {
  const server = spawn(process.execPath, ["scripts/server.mjs", `--port=${port}`, "--root=dist"], {
    cwd: projectRoot,
    env: browserEnvironment(),
    stdio: ["ignore", "pipe", "pipe"]
  });
  let logs = "";
  server.stdout?.on("data", (chunk) => {
    logs += chunk.toString();
  });
  server.stderr?.on("data", (chunk) => {
    logs += chunk.toString();
  });
  for (let attempt = 0; attempt < 120; attempt += 1) {
    const healthy = await new Promise((resolveHealth) => {
      const request = httpGet({ host: "127.0.0.1", port, path: "/__health", timeout: 1000 }, (response) => {
        response.resume();
        response.on("end", () => resolveHealth(response.statusCode === 200));
      });
      request.on("error", () => resolveHealth(false));
      request.on("timeout", () => {
        request.destroy();
        resolveHealth(false);
      });
    });
    if (healthy) {
      return {
        port,
        url: `http://127.0.0.1:${port}`,
        server,
        logs: () => logs,
        stop: () => {
          if (server.exitCode === null && !server.killed) server.kill("SIGTERM");
          setTimeout(() => {
            if (server.exitCode === null) server.kill("SIGKILL");
          }, 2000).unref?.();
        }
      };
    }
    await new Promise((resolveWait) => setTimeout(resolveWait, 100));
  }
  server.kill("SIGKILL");
  throw new Error(`static server did not become healthy:\n${logs}`);
}

export function getFreePort() {
  return new Promise((resolvePort, reject) => {
    const probe = createNetServer();
    probe.on("error", reject);
    probe.listen(0, "127.0.0.1", () => {
      const address = probe.address();
      const port = typeof address === "object" && address ? address.port : 0;
      probe.close(() => resolvePort(port));
    });
  });
}

export async function launchBrowser() {
  const executablePath = existsSync(CHROME_PATH) ? CHROME_PATH : chromium.executablePath();
  return chromium.launch({
    headless: true,
    executablePath,
    env: browserEnvironment(),
    args: [
      "--no-sandbox",
      "--disable-dev-shm-usage",
      "--enable-precise-memory-info",
      "--js-flags=--expose-gc",
      "--no-proxy-server",
      "--disable-extensions",
      "--disable-background-networking",
      "--disable-background-timer-throttling",
      "--disable-renderer-backgrounding",
      "--disable-backgrounding-occluded-windows",
      "--disable-breakpad",
      "--disable-crash-reporter",
      "--disable-gpu",
      "--no-first-run",
      "--no-default-browser-check",
      "--renderer-process-limit=1",
      "--disable-site-isolation-trials",
      "--disable-features=Translate,BackForwardCache,MediaRouter,OptimizationHints"
    ]
  });
}

export async function waitForAppReady(page, timeoutMs = 25_000) {
  await page.waitForSelector('html[data-app-ready="true"]', { timeout: timeoutMs });
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

export function percentile(samples, ratio) {
  if (samples.length === 0) return 0;
  const sorted = [...samples].sort((left, right) => left - right);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * ratio) - 1));
  return sorted[index] ?? 0;
}

export class RssSampler {
  constructor() {
    this.samples = [];
    this.timer = null;
  }

  start() {
    this.sample();
    this.timer = setInterval(() => this.sample(), 250);
    return this;
  }

  sample() {
    try {
      const output = execFileSync("ps", ["-eo", "pid,ppid,rss,args"], { encoding: "utf8" });
      let maxRendererKb = 0;
      let sumRendererKb = 0;
      let rendererCount = 0;
      for (const line of output.split("\n").slice(1)) {
        if (!line.includes(CHROME_PATH) || !line.includes("--type=renderer")) continue;
        const columns = line.trim().split(/\s+/);
        const rssKb = Number(columns[2]);
        if (!Number.isFinite(rssKb)) continue;
        rendererCount += 1;
        maxRendererKb = Math.max(maxRendererKb, rssKb);
        sumRendererKb += rssKb;
      }
      this.samples.push({ at: Date.now(), rendererCount, maxRendererKb, sumRendererKb });
    } catch {
      // 瞬时采样失败忽略。
    }
  }

  stop() {
    if (this.timer) clearInterval(this.timer);
    this.sample();
    const peak = this.samples.reduce((peakValue, item) => Math.max(peakValue, item.maxRendererKb), 0);
    const sumPeak = this.samples.reduce((peakValue, item) => Math.max(peakValue, item.sumRendererKb), 0);
    return { peakRendererMiB: peak / 1024, peakAllRenderersMiB: sumPeak / 1024, samples: this.samples.length };
  }
}

/** 从工程内随附数据集读取基准真值（与页面同一批文件、同一构建）。 */
export function loadDataset(scale) {
  const scaleDir = join(projectRoot, "public", "data", scale);
  const manifest = JSON.parse(readFileSync(join(scaleDir, "project.json"), "utf8"));
  const shards = new Map();
  for (const file of readdirSync(join(scaleDir, "zones"))) {
    if (!file.endsWith(".json")) continue;
    const shard = JSON.parse(readFileSync(join(scaleDir, "zones", file), "utf8"));
    shards.set(shard.zone.id, shard);
  }
  return { scaleDir, manifest, shards };
}

export function attachRequestLog(page) {
  const requests = [];
  page.on("request", (request) => {
    requests.push({
      url: request.url(),
      method: request.method(),
      resourceType: request.resourceType(),
      startedAt: performanceNow()
    });
  });
  page.on("response", (response) => {
    const record = requests.find((item) => item.url === response.url() && item.status === undefined);
    if (record) record.status = response.status();
  });
  page.on("requestfailed", (request) => {
    const record = requests.find((item) => item.url === request.url() && item.status === undefined);
    if (record) {
      record.status = 0;
      record.failed = request.failure()?.errorText ?? "failed";
    }
  });
  return requests;
}

function performanceNow() {
  return Number(process.hrtime.bigint() / 1000000n) / 1000;
}

export function isBudgetResource(url, resourceType) {
  if (/\.(?:js|mjs|css)(?:\?|$)/i.test(url)) return resourceType === "script" || resourceType === "stylesheet" || /\.(?:js|mjs|css)/i.test(url);
  if (/\/icons\//.test(url) || /\.(?:svg|png|jpe?g|webp|gif|avif|ico)(?:\?|$)/i.test(url)) return true;
  if (/\.(?:woff2?|ttf|otf|eot)(?:\?|$)/i.test(url)) return true;
  return false;
}

export function categoryOf(url) {
  if (/\.(?:js|mjs)(?:\?|$)/i.test(url)) return "script";
  if (/\.css(?:\?|$)/i.test(url)) return "style";
  if (/\.(?:woff2?|ttf|otf|eot)(?:\?|$)/i.test(url)) return "font";
  if (/\/icons\//.test(url) || /\.(?:svg|png|jpe?g|webp|gif|avif|ico)(?:\?|$)/i.test(url)) return "icon";
  if (/\/data\//.test(url) || /\.json(?:\?|$)/i.test(url)) return "data";
  return "other";
}

export function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
