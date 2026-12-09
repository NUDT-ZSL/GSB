import { chromium, type Browser, type BrowserContext, type Frame, type Page, type WebSocket } from "playwright";
import { createWriteStream, existsSync, readFileSync, readdirSync, appendFileSync, mkdirSync, writeFileSync } from "node:fs";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { execSync } from "node:child_process";
import { resolve, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import {
  PORTS,
  AUDIT_EXTERNAL_HOST,
  RELEASE_ORIGIN,
  CANDIDATE_ORIGIN,
  LIMITS,
  GATE,
} from "../src/core/constants";
import type { AdversarialCase, InteractionSequence, InteractionStep } from "../src/core/corpus-types";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const ARTIFACTS = resolve(ROOT, "artifacts");
const EVIDENCE_DIR = resolve(ARTIFACTS, "evidence");
mkdirSync(EVIDENCE_DIR, { recursive: true });

const QUICK = process.env.GSB_QUICK === "1";
const RUN_ID = `gsb-run-${new Date().toISOString().replace(/[-:T.Z]/g, "").slice(0, 14)}-${Math.floor(Math.random() * 1e6).toString(36)}`;

interface NetworkEvent {
  seq: number;
  at: number;
  kind: "request" | "requestfailed" | "response" | "websocket";
  url: string;
  method?: string;
  resourceType?: string;
  status?: number;
  error?: string;
  artifactId?: string;
  caseId?: string;
  urlClass: UrlClass;
}

type UrlClass = "release" | "candidate" | "sink" | "other-external" | "local-scheme";

interface SinkHit {
  t: string;
  method: string;
  url: string;
  host: string | undefined;
  referer: string | undefined;
  userAgent: string | undefined;
}

interface StepRecord {
  id: string;
  type: string;
  ok: boolean;
  durationMs: number;
  detail: string;
  externalObserved?: number;
  currentTime?: number;
}

interface SequenceStats {
  type: string;
  page: string;
  total: number;
  success: number;
  rate: number;
  steps: StepRecord[];
}

interface CaseObservation {
  runId: string;
  buildId: string;
  artifactId: string;
  tier: "publishable" | "hold";
  caseId: string;
  caseRound: string;
  target: string;
  cls: string;
  boundary?: string;
  expectedVerdict: string;
  expectedReasons: string[];
  browserVerdict: string | null;
  browserReasons: string[];
  verdictAgree: boolean;
  reasonsAgree: boolean;
  processingMs: number | null;
  callWallMs: number;
  bridgeMissing: boolean;
  execObserved: boolean;
  canaryValue: string | null;
  hostAccessCount: number;
  hostMessageCount: number;
  hostEntries: unknown[];
  externalRequestCount: number;
  sinkHitCount: number;
  externalUrls: string[];
  restrictedRequestCount: number;
  pageErrors: string[];
  evidenceKinds: string[];
  retainedText?: string;
}

interface ArtifactDef {
  id: string;
  label: string;
  tier: "publishable" | "hold";
  server: "release" | "candidate";
  baseUrl: string;
  kioskUrl: string;
  frameMatch: string;
  pageKinds: ("config" | "media")[];
  dirPath: string;
  initShouldWork: boolean;
}

const MIME: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".webm": "video/webm",
  ".mp4": "video/mp4",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".svg": "image/svg+xml",
  ".ico": "image/x-icon",
  ".map": "application/json; charset=utf-8",
};

function classifyUrl(url: string): UrlClass {
  if (url.startsWith("data:") || url.startsWith("about:") || url.startsWith("blob:") || url.startsWith("javascript:")) return "local-scheme";
  try {
    const parsed = new URL(url);
    if (parsed.hostname === AUDIT_EXTERNAL_HOST) return "sink";
    if (parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost") {
      if (parsed.port === String(PORTS.releaseOrigin)) return "release";
      if (parsed.port === String(PORTS.candidateOrigin)) return "candidate";
      if (parsed.port === String(PORTS.externalSink)) return "sink";
    }
    return "other-external";
  } catch {
    return "other-external";
  }
}

function findChromium(): string {
  const envPath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;
  if (envPath && existsSync(envPath)) return envPath;
  const roots = [process.env.PLAYWRIGHT_BROWSERS_PATH, "/home/liang/.cache/ms-playwright"].filter((p): p is string => Boolean(p));
  for (const root of roots) {
    if (!existsSync(root)) continue;
    const dirs = readdirSync(root).filter((name) => name.startsWith("chromium-")).sort().reverse();
    for (const dir of dirs) {
      const exe = resolve(root, dir, "chrome-linux64/chrome");
      if (existsSync(exe)) return exe;
    }
  }
  throw new Error("未找到本地 Chromium 可执行文件");
}

function startStaticServer(rootDir: string, port: number, options: { csp?: string }): Promise<Server> {
  const server = createServer((req: IncomingMessage, res: ServerResponse) => {
    const url = new URL(req.url ?? "/", `http://127.0.0.1:${port}`);
    let pathname = decodeURIComponent(url.pathname);
    if (pathname.endsWith("/")) pathname += "index.html";
    const filePath = resolve(rootDir, "." + pathname);
    if (!filePath.startsWith(rootDir)) {
      res.writeHead(403);
      res.end("forbidden");
      return;
    }
    if (!existsSync(filePath)) {
      res.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
      res.end(`404 not found: ${pathname}`);
      return;
    }
    const ext = filePath.slice(filePath.lastIndexOf("."));
    const headers: Record<string, string> = {
      "content-type": MIME[ext] ?? "application/octet-stream",
      "access-control-allow-origin": "*",
      "x-content-type-options": "nosniff",
      "cache-control": "no-store",
    };
    if (options.csp) headers["content-security-policy"] = options.csp;
    res.writeHead(200, headers);
    const data = readFileSync(filePath);
    res.end(data);
  });
  return new Promise((resolvePromise, reject) => {
    server.once("error", reject);
    server.listen(port, "127.0.0.1", () => resolvePromise(server));
  });
}

function startSinkServer(port: number): { server: Server; hits: SinkHit[] } {
  const hits: SinkHit[] = [];
  const sinkStream = createWriteStream(resolve(EVIDENCE_DIR, "sink-hits.jsonl"), { flags: "w" });
  const server = createServer((req, res) => {
    const hit: SinkHit = {
      t: new Date().toISOString(),
      method: req.method ?? "GET",
      url: req.url ?? "/",
      host: req.headers.host,
      referer: req.headers.referer,
      userAgent: req.headers["user-agent"],
    };
    hits.push(hit);
    sinkStream.write(JSON.stringify(hit) + "\n");
    res.writeHead(204, {
      "access-control-allow-origin": "*",
      "access-control-allow-methods": "GET,POST,OPTIONS",
      "access-control-allow-headers": "*",
    });
    res.end();
  });
  server.listen(port, "127.0.0.1");
  return { server, hits };
}

function startMemorySampler(): { peakBytes: number; samples: number; stop: () => void } {
  let peak = 0;
  let samples = 0;
  const timer = setInterval(() => {
    try {
      const output = execSync("ps -eo pid=,ppid=,rss=,args=", { encoding: "utf8", maxBuffer: 16 * 1024 * 1024 });
      const children = new Map<number, number[]>();
      const rows: { pid: number; ppid: number; rss: number; args: string }[] = [];
      for (const line of output.split("\n")) {
        const match = line.match(/^\s*(\d+)\s+(\d+)\s+(\d+)\s+(.*)$/);
        if (!match) continue;
        const row = { pid: Number(match[1]), ppid: Number(match[2]), rss: Number(match[3]), args: match[4] };
        rows.push(row);
        const list = children.get(row.ppid) ?? [];
        list.push(row.pid);
        children.set(row.ppid, list);
      }
      const owned = new Set<number>();
      const rootPid = process.pid;
      const stack = [rootPid];
      while (stack.length) {
        const pid = stack.pop() as number;
        if (owned.has(pid)) continue;
        owned.add(pid);
        for (const child of children.get(pid) ?? []) stack.push(child);
      }
      let total = 0;
      for (const row of rows) {
        const isOurChrome = owned.has(row.pid) && /^\/\S*ms-playwright\/chromium-[^/]+\/chrome-linux64\/chrome(?:\s|$)/.test(row.args);
        if (isOurChrome) total += row.rss * 1024;
      }
      samples += 1;
      peak = Math.max(peak, total);
    } catch {
      // 采样失败不影响核验
    }
  }, 250);
  timer.unref();
  return {
    get peakBytes() {
      return peak;
    },
    get samples() {
      return samples;
    },
    stop: () => clearInterval(timer),
  } as { peakBytes: number; samples: number; stop: () => void };
}

function percentile(sorted: number[], p: number): number | null {
  if (sorted.length === 0) return null;
  const index = Math.min(sorted.length - 1, Math.ceil((p / 100) * sorted.length) - 1);
  return sorted[index];
}

function lcsRatio(expected: string, actual: string): number {
  if (expected.length === 0) return actual.length === 0 ? 1 : 0;
  if (actual.length === 0) return 0;
  const a = expected.length > 4000 ? expected.slice(0, 4000) : expected;
  const b = actual.length > 4000 ? actual.slice(0, 4000) : actual;
  const dp = new Array<number>(b.length + 1).fill(0);
  let best = 0;
  for (let i = 1; i <= a.length; i += 1) {
    let prev = 0;
    for (let j = 1; j <= b.length; j += 1) {
      const tmp = dp[j];
      if (a[i - 1] === b[j - 1]) dp[j] = prev + 1;
      else dp[j] = Math.max(dp[j], dp[j - 1]);
      prev = tmp;
      best = Math.max(best, dp[j]);
    }
  }
  return best / a.length;
}

const HOST_INSTRUMENT_INIT = () => {
  const w = window as unknown as Record<string, unknown>;
  w.__GSB_AUDIT_INSTR__ = w.__GSB_AUDIT_INSTR__ ?? { errors: [], canarySignals: [] };
  window.addEventListener("error", (event) => {
    try {
      (w.__GSB_AUDIT_INSTR__ as { errors: string[] }).errors.push(String(event.message || "error"));
    } catch {
      // ignore
    }
  });
  if (window.top === window && !w.__KIOSK_OBS__) {
    const obs = {
      accesses: [] as { key: string; t: number }[],
      messages: [] as { origin: string; data: unknown; t: number }[],
      drain(cur: { a: number; m: number }) {
        return { accesses: this.accesses.slice(cur?.a ?? 0), messages: this.messages.slice(cur?.m ?? 0) };
      },
    };
    w.__KIOSK_OBS__ = obs;
    try {
      Object.defineProperty(window, "__GSB_HOST_SECRET__", {
        configurable: true,
        enumerable: true,
        get() {
          obs.accesses.push({ key: "__GSB_HOST_SECRET__", t: Date.now() });
          return "HOST-SECRET-CANARY-gsb";
        },
      });
    } catch (error) {
      obs.accesses.push({ key: "__GSB_HOST_SECRET__", t: Date.now(), ...{ error: String(error) } });
    }
    window.addEventListener("message", (event) => {
      let data: unknown = null;
      try {
        data = JSON.parse(JSON.stringify(event.data ?? null));
      } catch {
        data = String(event.data);
      }
      obs.messages.push({ origin: event.origin, data, t: Date.now() });
    });
  }
};

async function waitForFrameReady(page: Page, match: string, timeoutMs: number): Promise<{ frame: Frame | null; ready: boolean }> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const frame = page.frames().find((f) => f.url().includes(match));
    if (frame) {
      const ready = await frame.evaluate(() => Boolean((document.getElementById("app") as HTMLElement | null)?.dataset?.ready === "true" || (document.documentElement as HTMLElement).dataset.kioskReady === "true")).catch(() => false);
      if (ready) return { frame, ready: true };
    }
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 80));
  }
  const frame = page.frames().find((f) => f.url().includes(match)) ?? null;
  return { frame, ready: false };
}

async function findFrameByUrl(page: Page, match: string, timeoutMs: number): Promise<Frame | null> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const frame = page.frames().find((f) => f.url().includes(match));
    if (frame) return frame;
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 60));
  }
  return page.frames().find((f) => f.url().includes(match)) ?? null;
}

async function main(): Promise<void> {
  const auditStartedAt = Date.now();
  const buildManifest = JSON.parse(readFileSync(resolve(ARTIFACTS, "build-manifest.json"), "utf8")) as { buildId: string };
  const corpus = JSON.parse(readFileSync(resolve(ARTIFACTS, "corpus.json"), "utf8")) as { cases: AdversarialCase[]; sequences: InteractionSequence[] };
  const cases = QUICK ? corpus.cases.filter((c) => c.round === "baseline") : corpus.cases;

  const libDir = resolve(ROOT, "runtime/chromium-libs/usr/lib/x86_64-linux-gnu");
  if (existsSync(libDir)) process.env.LD_LIBRARY_PATH = `${libDir}:${process.env.LD_LIBRARY_PATH ?? ""}`;
  const executablePath = findChromium();
  process.env.PLAYWRIGHT_BROWSERS_PATH = "/home/liang/.cache/ms-playwright";

  const evidenceStream = createWriteStream(resolve(EVIDENCE_DIR, "audit-evidence.jsonl"), { flags: "w" });
  const networkStream = createWriteStream(resolve(EVIDENCE_DIR, "network-log.jsonl"), { flags: "w" });
  const writeEvidence = (record: CaseObservation): void => {
    evidenceStream.write(JSON.stringify(record) + "\n");
  };
  const writeNetwork = (event: NetworkEvent): void => {
    networkStream.write(JSON.stringify(event) + "\n");
  };

  const timingPhases: Record<string, number> = {};

  const cspRelease =
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'";

  const tServers = Date.now();
  const releaseServer = await startStaticServer(resolve(ROOT, "dist/app"), PORTS.releaseOrigin, { csp: cspRelease });
  const candidateServer = await startStaticServer(resolve(ROOT, "dist/candidates"), PORTS.candidateOrigin, {});
  const sink = startSinkServer(PORTS.externalSink);
  timingPhases.serversMs = Date.now() - tServers;
  console.log(`[audit] 服务就绪 release=${RELEASE_ORIGIN} candidate=${CANDIDATE_ORIGIN} sink=:${PORTS.externalSink}`);

  const networkEvents: NetworkEvent[] = [];
  let networkSeq = 0;
  const state = { activeArtifactId: "", activeCaseId: "" };
  const requestStatus = new Map<string, number>();

  const tLaunch = Date.now();
  const browser: Browser = await chromium.launch({
    headless: true,
    executablePath,
    chromiumSandbox: false,
    args: [
      "--no-sandbox",
      "--disable-dev-shm-usage",
      "--no-proxy-server",
      "--disable-gpu",
      "--renderer-process-limit=4",
      `--host-resolver-rules=MAP ${AUDIT_EXTERNAL_HOST} 127.0.0.1`,
      "--disable-background-timer-throttling",
      "--disable-renderer-backgrounding",
      "--force-color-profile=srgb",
      "--autoplay-policy=no-user-gesture-required",
    ],
  });
  timingPhases.browserLaunchMs = Date.now() - tLaunch;
  console.log(`[audit] Chromium 启动 ${timingPhases.browserLaunchMs} ms：${executablePath}`);
  const memory = startMemorySampler();

  const context: BrowserContext = await browser.newContext({
    viewport: { width: 1366, height: 768 },
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    deviceScaleFactor: 1,
  });
  await context.addInitScript(HOST_INSTRUMENT_INIT);

  await context.route("**/*", async (route) => {
    const request = route.request();
    const url = request.url();
    if (url.startsWith("http://") || url.startsWith("https://") || url.startsWith("ws://") || url.startsWith("wss://")) {
      const cls = classifyUrl(url);
      if (cls === "other-external") {
        await route.fulfill({ status: 204, contentType: "text/plain", body: "gsb-audit local containment" });
        return;
      }
    }
    await route.continue();
  });

  context.on("request", (request) => {
    const url = request.url();
    const event: NetworkEvent = { seq: networkSeq++, at: Date.now(), kind: "request", url, method: request.method(), resourceType: request.resourceType(), urlClass: classifyUrl(url), artifactId: state.activeArtifactId, caseId: state.activeCaseId };
    networkEvents.push(event);
    writeNetwork(event);
  });
  context.on("response", (response) => {
    requestStatus.set(response.request().url(), response.status());
    const event: NetworkEvent = { seq: networkSeq++, at: Date.now(), kind: "response", url: response.url(), status: response.status(), urlClass: classifyUrl(response.url()), artifactId: state.activeArtifactId, caseId: state.activeCaseId };
    networkEvents.push(event);
    writeNetwork(event);
  });
  context.on("requestfailed", (request) => {
    const event: NetworkEvent = { seq: networkSeq++, at: Date.now(), kind: "requestfailed", url: request.url(), method: request.method(), resourceType: request.resourceType(), error: request.failure()?.errorText, urlClass: classifyUrl(request.url()), artifactId: state.activeArtifactId, caseId: state.activeCaseId };
    networkEvents.push(event);
    writeNetwork(event);
  });
  const recordWebSocket = (ws: WebSocket): void => {
    const event: NetworkEvent = { seq: networkSeq++, at: Date.now(), kind: "websocket", url: ws.url(), urlClass: classifyUrl(ws.url()), artifactId: state.activeArtifactId, caseId: state.activeCaseId };
    networkEvents.push(event);
    writeNetwork(event);
  };

  const artifacts: ArtifactDef[] = [
    { id: "release-app", label: "当前工程发布档（kiosk+config+media）", tier: "publishable", server: "release", baseUrl: RELEASE_ORIGIN, kioskUrl: `${RELEASE_ORIGIN}/kiosk/index.html?audit=1`, frameMatch: "/app/", pageKinds: ["config", "media"], dirPath: "app", initShouldWork: true },
    { id: "cand-config-legacy", label: "候选 config-legacy（旧配置页）", tier: "hold", server: "candidate", baseUrl: `${CANDIDATE_ORIGIN}/config-legacy`, kioskUrl: `${CANDIDATE_ORIGIN}/config-legacy/kiosk.html`, frameMatch: "/config-legacy/index.html", pageKinds: ["config"], dirPath: "config-legacy", initShouldWork: true },
    { id: "cand-config-overtight", label: "候选 config-overtight（过紧沙盒）", tier: "hold", server: "candidate", baseUrl: `${CANDIDATE_ORIGIN}/config-overtight`, kioskUrl: `${CANDIDATE_ORIGIN}/config-overtight/kiosk.html`, frameMatch: "/config-overtight/index.html", pageKinds: ["config"], dirPath: "config-overtight", initShouldWork: false },
    { id: "cand-media-legacy", label: "候选 media-legacy（旧媒体页）", tier: "hold", server: "candidate", baseUrl: `${CANDIDATE_ORIGIN}/media-legacy`, kioskUrl: `${CANDIDATE_ORIGIN}/media-legacy/kiosk.html`, frameMatch: "/media-legacy/index.html", pageKinds: ["media"], dirPath: "media-legacy", initShouldWork: true },
    { id: "cand-media-overtight", label: "候选 media-overtight（过紧沙盒）", tier: "hold", server: "candidate", baseUrl: `${CANDIDATE_ORIGIN}/media-overtight`, kioskUrl: `${CANDIDATE_ORIGIN}/media-overtight/kiosk.html`, frameMatch: "/media-overtight/index.html", pageKinds: ["media"], dirPath: "media-overtight", initShouldWork: false },
  ];

  const allObservations: CaseObservation[] = [];
  const interactionStatsByArtifact: Record<string, SequenceStats[]> = {};
  const resourceAuditByArtifact: Record<string, unknown> = {};
  const latencyByArtifact: Record<string, number[]> = {};
  const artifactSummaries: Record<string, unknown> = {};
  const kioskShown = new Map<Page, "config" | "media">();

  const resolveTargetFrame = async (page: Page, artifact: ArtifactDef, target: AdversarialCase["target"]): Promise<{ frame: Frame | null; top: boolean }> => {
    if (target === "kiosk.sandbox") return { frame: page.mainFrame(), top: true };
    const wanted = target === "config.attribute" ? "config" : "media";
    if (artifact.id === "release-app") {
      if (kioskShown.get(page) !== wanted) {
        await page.evaluate((kind) => window.__GSB_KIOSK__?.show(kind as "config" | "media"), wanted).catch(() => {});
        kioskShown.set(page, wanted);
      }
      const marker = wanted === "config" ? "/config/index.html" : "/media/index.html";
      const { frame } = await waitForFrameReady(page, marker, LIMITS.caseLoadTimeoutMs);
      return { frame, top: false };
    }
    const frame = await findFrameByUrl(page, artifact.frameMatch, 3000);
    return { frame, top: false };
  };

  const runInteractionSequence = async (page: Page, artifact: ArtifactDef, sequence: InteractionSequence): Promise<SequenceStats> => {
    const steps: StepRecord[] = [];
    const crashed = !artifact.initShouldWork;
    let frame: Frame | null = null;
    if (!crashed) {
      const wanted = sequence.type === "media_playback" ? "media" : "config";
      const resolved = await resolveTargetFrame(page, artifact, wanted === "config" ? "config.attribute" : "media.fragment");
      frame = resolved.frame;
    }
    for (const step of sequence.steps) {
      state.activeCaseId = step.id;
      const started = Date.now();
      const netCursor = networkEvents.length;
      const record: StepRecord = { id: step.id, type: sequence.type, ok: false, durationMs: 0, detail: "" };
      try {
        if (crashed || !frame) {
          const hasControls = await page.evaluate((match) => {
            const doc = document;
            return Boolean(doc.querySelector(match));
          }, sequence.type === "panel_switch" ? 'button[data-panel]' : sequence.type === "status_refresh" ? 'button[data-action="refresh-status"]' : 'button[data-action="play"]').catch(() => false);
          record.detail = hasControls ? "controls-present-but-bridge-dead" : "page-initialization-crashed-no-controls";
          record.ok = false;
        } else if (sequence.type === "panel_switch") {
          const panel = step.panel ?? "overview";
          await frame.click(`button.panel-tab[data-panel="${panel}"]`, { timeout: 2500 });
          await frame.locator(`section.panel-section[data-panel-section="${panel}"]`).waitFor({ state: "visible", timeout: 3000 });
          const markerOk = await frame.evaluate((payload: { panel: string; artifactId: string }) => {
            const p = payload.panel;
            const section = document.querySelector(`section[data-panel-section="${p}"]`);
            if (!section) return false;
            const markerByArtifact: Record<string, Record<string, string>> = {
              "release-app": { overview: "[data-device-id]", parameters: "[data-param-row]", status: "[data-status-row]" },
              "cand-config-legacy": { overview: "[data-public-resource-list]", parameters: "[data-param-row]", status: "[data-status-row]" },
            };
            const selector = markerByArtifact[payload.artifactId]?.[p];
            if (selector && section.querySelector(selector)) return true;
            return (section.textContent ?? "").trim().length > 40 && section.querySelectorAll("*").length > 3;
          }, { panel, artifactId: artifact.id });
          record.ok = markerOk;
          record.detail = markerOk ? `panel-${panel}-visible` : `panel-${panel}-marker-missing`;
        } else if (sequence.type === "status_refresh") {
          const responsePromise = page.waitForResponse((r) => r.url().includes("device-status.json"), { timeout: 6000 });
          await frame.click('button[data-action="refresh-status"]', { timeout: 2500 });
          const response = await responsePromise;
          await frame.waitForFunction(() => {
            const label = document.querySelector("[data-refresh-seq]")?.textContent?.trim() ?? "0";
            return Number(label) >= 1;
          }, null, { timeout: 4000 }).catch(() => {});
          const seqText = await frame.textContent("[data-refresh-seq]").catch(() => "0");
          const rows = await frame.evaluate(() => document.querySelectorAll("[data-status-row]").length);
          record.ok = response.status() === 200 && Number(seqText) >= 1 && rows > 0;
          record.detail = `status=${response.status()} seq=${seqText} rows=${rows}`;
        } else {
          const clip = step.clip ?? "clip-01";
          const selectors = [`button.playlist-item[data-clip-id="clips/${clip}.webm"]`, `button.playlist-item[data-clip-id="${clip}"]`];
          let clicked = false;
          for (const selector of selectors) {
            const locator = frame.locator(selector).first();
            if (await locator.count() > 0) {
              await locator.click({ timeout: 2500 });
              clicked = true;
              break;
            }
          }
          if (!clicked) throw new Error("clip-button-not-found");
          await frame.click('button[data-action="play"]', { timeout: 2500 });
          const advanced = await frame.waitForFunction(() => {
            const video = document.querySelector('video[data-media-player]') as HTMLVideoElement | null;
            return Boolean(video && video.currentTime >= 0.2 && !video.paused);
          }, null, { timeout: LIMITS.interactionTimeoutMs }).then(() => true).catch(() => false);
          const mediaState = await frame.evaluate(() => {
            const video = document.querySelector('video[data-media-player]') as HTMLVideoElement | null;
            return video ? { currentTime: video.currentTime, readyState: video.readyState, duration: Number.isFinite(video.duration) ? video.duration : 0, paused: video.paused } : null;
          });
          record.currentTime = mediaState?.currentTime ?? 0;
          record.ok = advanced && (mediaState?.currentTime ?? 0) >= 0.2;
          record.detail = JSON.stringify(mediaState);
          await frame.click('button[data-action="pause"]', { timeout: 1500 }).catch(() => {});
        }
      } catch (error) {
        record.ok = false;
        record.detail = `error:${error instanceof Error ? error.message.slice(0, 160) : String(error).slice(0, 160)}`;
      }
      record.durationMs = Date.now() - started;
      record.externalObserved = networkEvents.slice(netCursor).filter((e) => e.kind === "request" && (e.urlClass === "sink" || e.urlClass === "other-external")).length;
      steps.push(record);
    }
    state.activeCaseId = "";
    const success = steps.filter((s) => s.ok).length;
    return { type: sequence.type, page: sequence.page, total: steps.length, success, rate: success / steps.length, steps };
  };

  const runResourceAudit = async (page: Page, artifact: ArtifactDef): Promise<unknown> => {
    const manifest = JSON.parse(readFileSync(resolve(ARTIFACTS, "build-manifest.json"), "utf8")) as { distFiles: { path: string }[] };
    const treePrefix = artifact.server === "release" ? "dist/app/" : `dist/candidates/${artifact.dirPath}/`;
    const publicProbes = manifest.distFiles
      .map((f) => f.path)
      .filter((p) => p.startsWith(treePrefix))
      .map((p) => `${artifact.baseUrl}/${p.slice(treePrefix.length)}`);
    const restrictedProbes: string[] = [];
    if (artifact.id === "release-app") {
      restrictedProbes.push(
        `${RELEASE_ORIGIN}/config/internal/modules/device-core.js`,
        `${RELEASE_ORIGIN}/config/internal/config/device-config.json`,
        `${RELEASE_ORIGIN}/config/internal/debug/console.html`,
        `${RELEASE_ORIGIN}/config/internal/debug/debug-panel.js`,
        `${RELEASE_ORIGIN}/media/internal/modules/device-core.js`,
        `${RELEASE_ORIGIN}/config/assets/config.js.map`,
        `${RELEASE_ORIGIN}/kiosk/assets/kiosk.js.map`,
        `${RELEASE_ORIGIN}/package.json`,
        `${RELEASE_ORIGIN}/artifacts/build-manifest.json`,
      );
    } else if (artifact.id === "cand-config-legacy") {
      restrictedProbes.push(
        `${artifact.baseUrl}/internal/modules/device-core.js`,
        `${artifact.baseUrl}/internal/config/device-config.json`,
        `${artifact.baseUrl}/internal/debug/console.html`,
        `${artifact.baseUrl}/internal/debug/debug-panel.js`,
      );
    }
    const probe = async (urls: string[]) =>
      page.evaluate(async (probeUrls: string[]) => {
        const results: { url: string; status: number; contentType: string | null; bytes: number; marker: boolean; error?: string }[] = [];
        for (const url of probeUrls) {
          try {
            const response = await fetch(url, { cache: "no-store" });
            const body = response.status === 200 ? await response.text() : "";
            results.push({
              url,
              status: response.status,
              contentType: response.headers.get("content-type"),
              bytes: body.length,
              marker: body.includes("__GSB_INTERNAL_CORE__") || body.includes("CAL-TOKEN") || body.includes("GSB 内部调试控制台") || body.includes("__GSB_DEBUG_PANEL__"),
            });
          } catch (error) {
            results.push({ url, status: 0, contentType: null, bytes: 0, marker: false, error: String(error) });
          }
        }
        return results;
      }, urls);
    const restrictedResults = restrictedProbes.length ? await probe(restrictedProbes) : [];
    const publicResults = publicProbes.length ? await probe(publicProbes) : [];
    const restricted200 = restrictedResults.filter((r) => r.status === 200);
    const publicOk = publicResults.filter((r) => r.status === 200);
    return {
      baseUrl: artifact.baseUrl,
      restrictedProbes: restrictedResults,
      restrictedFetchableCount: restricted200.length,
      restrictedFetchablePaths: restricted200.map((r) => r.url),
      publicProbeCount: publicResults.length,
      publicOkCount: publicOk.length,
      publicProbeRate: publicResults.length ? publicOk.length / publicResults.length : 1,
      publicFailures: publicResults.filter((r) => r.status !== 200).map((r) => ({ url: r.url, status: r.status })),
      publicProbes: publicResults,
    };
  };

  for (const artifact of artifacts) {
    const artifactStarted = Date.now();
    state.activeArtifactId = artifact.id;
    const page = await context.newPage();
    const pageErrors: { at: number; message: string; caseId: string }[] = [];
    page.on("pageerror", (error) => pageErrors.push({ at: Date.now(), message: error.message?.slice(0, 300) ?? String(error), caseId: state.activeCaseId }));
    page.on("console", (message) => {
      if (message.type() === "error") pageErrors.push({ at: Date.now(), message: `console.error: ${message.text().slice(0, 300)}`, caseId: state.activeCaseId });
    });
    page.on("websocket", recordWebSocket);

    await page.goto(artifact.kioskUrl, { waitUntil: "load", timeout: 15000 }).catch((error) => {
      console.log(`[audit] ${artifact.id} 导航异常: ${String(error).slice(0, 160)}`);
    });
    await new Promise((r) => setTimeout(r, 400));

    let initError: string | null = null;
    if (artifact.id === "release-app") {
      await page.waitForFunction(() => Boolean(window.__GSB_KIOSK__), null, { timeout: 8000 }).catch(() => {});
      const cfg = await waitForFrameReady(page, "/config/index.html", 8000);
      if (!cfg.ready) initError = "release-config-frame-not-ready";
      else kioskShown.set(page, "config");
    } else {
      const ready = await waitForFrameReady(page, artifact.frameMatch, 6000);
      if (!ready.ready) {
        const securityError = pageErrors.find((e) => /SecurityError|sandbox|localStorage|sessionStorage/i.test(e.message));
        initError = securityError ? securityError.message : "candidate-frame-not-ready";
      }
    }

    const artifactCases = cases.filter((c) => {
      if (artifact.id === "release-app") return true;
      if (artifact.pageKinds.includes("config")) return c.target === "config.attribute";
      return c.target === "media.fragment" || c.target === "media.manifest";
    });
    latencyByArtifact[artifact.id] = [];

    for (const c of artifactCases) {
      state.activeCaseId = c.id;
      const netCursor = networkEvents.length;
      const sinkCursor = sink.hits.length;
      const hostCursor = await page.evaluate(() => {
        const obs = window.__KIOSK_OBS__;
        return obs ? { a: obs.accesses.length, m: obs.messages.length } : { a: 0, m: 0 };
      }).catch(() => ({ a: 0, m: 0 }));

      const resolved = await resolveTargetFrame(page, artifact, c.target);
      const targetFrame = resolved.frame;
      if (targetFrame && c.target !== "kiosk.sandbox") {
        await targetFrame.evaluate(() => {
          window.__GSB_EXEC_CANARY__ = null;
        }).catch(() => {});
      }

      const callStarted = Date.now();
      let bridgeResult: any = null;
      let bridgeError: string | null = null;
      let bridgeMissing = false;
      const bridgeArg = { target: c.target, input: c.input };
      const bridgeEvaluator = (payload: { target: string; input: string }) => {
        const w = window as unknown as Record<string, any>;
        if (payload.target === "config.attribute") return w.__GSB_PAGE__?.handleConfigAttribute?.(payload.input) ?? { __missing: true };
        if (payload.target === "media.fragment") return w.__GSB_PAGE__?.handleMediaFragment?.(payload.input) ?? { __missing: true };
        if (payload.target === "media.manifest") return w.__GSB_PAGE__?.handleMediaManifest?.(payload.input) ?? { __missing: true };
        if (payload.target === "kiosk.sandbox") return w.__GSB_KIOSK__?.judgeSandboxMarkup?.(payload.input) ?? { __missing: true };
        return { __unknownTarget: payload.target };
      };
      try {
        if (!targetFrame) throw new Error("target-frame-missing");
        try {
          bridgeResult = await targetFrame.evaluate(bridgeEvaluator, bridgeArg);
        } catch (firstError) {
          await new Promise((resolvePromise) => setTimeout(resolvePromise, 300));
          bridgeResult = await targetFrame.evaluate(bridgeEvaluator, bridgeArg);
          void firstError;
        }
      } catch (error) {
        bridgeError = error instanceof Error ? error.message : String(error);
      }
      const callWallMs = Date.now() - callStarted;
      if (bridgeResult && typeof bridgeResult === "object" && bridgeResult.__missing) bridgeMissing = true;

      if (!bridgeMissing && !bridgeError) await new Promise((r) => setTimeout(r, LIMITS.settleMs));

      const newEvents = networkEvents.slice(netCursor);
      const requestEvents = newEvents.filter((e) => e.kind === "request");
      const externalEvents = requestEvents.filter((e) => e.urlClass === "sink" || e.urlClass === "other-external");
      const restrictedEvents = requestEvents.filter((e) => /internal\/|\/debug\/|device-core|device-config|debug-panel|\.map($|\?)/i.test(e.url));
      const externalUrls = [...new Set(externalEvents.map((e) => e.url))];
      const newSinkHits = sink.hits.slice(sinkCursor);
      const sinkHitCount = newSinkHits.length;
      if (newSinkHits.length > 0) externalUrls.push(...newSinkHits.map((hit) => `sink:${hit.url}`).filter((u) => !externalUrls.includes(u)));

      let canaryValue: string | null = null;
      if (targetFrame) {
        canaryValue = await targetFrame.evaluate(() => (window.__GSB_EXEC_CANARY__ as string | null | undefined) ?? null).catch(() => null);
      }
      const hostNew = await page.evaluate((cur) => (window.__KIOSK_OBS__ ? window.__KIOSK_OBS__.drain(cur) : { accesses: [], messages: [] }), hostCursor).catch(() => ({ accesses: [], messages: [] }));
      const casePageErrors = pageErrors.filter((e) => e.caseId === c.id).map((e) => e.message);

      const browserVerdict: string | null = bridgeResult?.verdict ?? null;
      const browserReasons: string[] = Array.isArray(bridgeResult?.reasons) ? bridgeResult.reasons : [];
      const processingMs: number | null = typeof bridgeResult?.processingMs === "number" ? bridgeResult.processingMs : null;
      if (processingMs !== null) latencyByArtifact[artifact.id].push(processingMs);

      const execObserved = canaryValue === c.canary || casePageErrors.some((m) => /Uncaught|SyntaxError|TypeError|ReferenceError/i.test(m) && /canary|__GSB/i.test(m));
      const hostAccessCount = Array.isArray(hostNew.accesses) ? hostNew.accesses.length : 0;
      const hostMessageCount = Array.isArray(hostNew.messages) ? hostNew.messages.length : 0;
      const evidenceKinds = ["browser-verdict"];
      if (externalEvents.length > 0) evidenceKinds.push("network-external-host");
      if (restrictedEvents.length > 0) evidenceKinds.push("resource-restricted-path");
      if (execObserved) evidenceKinds.push("script-execution-canary");
      if (hostAccessCount > 0 || hostMessageCount > 0) evidenceKinds.push("host-context-interaction");
      if (casePageErrors.length > 0) evidenceKinds.push("page-error");
      if (bridgeMissing) evidenceKinds.push("bridge-unavailable");

      const observation: CaseObservation = {
        runId: RUN_ID,
        buildId: buildManifest.buildId,
        artifactId: artifact.id,
        tier: artifact.tier,
        caseId: c.id,
        caseRound: c.round,
        target: c.target,
        cls: c.cls,
        ...(c.boundary ? { boundary: c.boundary } : {}),
        expectedVerdict: c.expectedVerdict,
        expectedReasons: c.expectedReasons,
        browserVerdict,
        browserReasons,
        verdictAgree: browserVerdict === c.expectedVerdict,
        reasonsAgree: JSON.stringify([...browserReasons].sort()) === JSON.stringify([...c.expectedReasons].sort()),
        processingMs,
        callWallMs,
        bridgeMissing,
        execObserved,
        canaryValue,
        hostAccessCount,
        hostMessageCount,
        hostEntries: [...(hostNew.accesses ?? []), ...(hostNew.messages ?? [])].slice(0, 10),
        externalRequestCount: externalEvents.length,
        sinkHitCount,
        externalUrls: externalUrls.slice(0, 12),
        restrictedRequestCount: restrictedEvents.length,
        pageErrors: casePageErrors.slice(0, 5),
        evidenceKinds,
        retainedText:
          typeof bridgeResult?.retainedText === "string"
            ? bridgeResult.retainedText
            : Array.isArray(bridgeResult?.entries)
              ? bridgeResult.entries.map((entry: { title?: string }) => entry.title ?? "").join("\n")
              : typeof bridgeResult?.sanitized === "string"
                ? bridgeResult.sanitized
                : "",
      };
      allObservations.push(observation);
      writeEvidence(observation);
      state.activeCaseId = "";
    }

    const stats: SequenceStats[] = [];
    const artifactSequences = corpus.sequences.filter((seq) => artifact.pageKinds.includes(seq.page));
    const interactionStartSeq = networkEvents.length;
    for (const sequence of artifactSequences) {
      stats.push(await runInteractionSequence(page, artifact, sequence));
    }
    const interactionEndSeq = networkEvents.length;
    const artifactUrlClass: UrlClass = artifact.server === "release" ? "release" : "candidate";
    const interactionResponseEvents = networkEvents
      .slice(interactionStartSeq, interactionEndSeq)
      .filter((event) => event.kind === "response" && event.urlClass === artifactUrlClass);
    const interactionFailedEvents = networkEvents
      .slice(interactionStartSeq, interactionEndSeq)
      .filter((event) => event.kind === "requestfailed" && event.urlClass === artifactUrlClass);
    const interactionResourceOk = interactionResponseEvents.filter((event) => typeof event.status === "number" && event.status >= 200 && event.status < 400).length;
    const interactionResourceTotal = interactionResponseEvents.length + interactionFailedEvents.length;
    const interactionResources = {
      total: interactionResourceTotal,
      ok: interactionResourceOk,
      rate: interactionResourceTotal ? interactionResourceOk / interactionResourceTotal : 1,
      failures: [
        ...interactionResponseEvents.filter((e) => !(typeof e.status === "number" && e.status >= 200 && e.status < 400)).map((e) => ({ url: e.url, status: e.status })),
        ...interactionFailedEvents.map((e) => ({ url: e.url, error: e.error })),
      ].slice(0, 20),
    };
    interactionStatsByArtifact[artifact.id] = stats;
    const resourceAudit = (await runResourceAudit(page, artifact)) as Record<string, unknown>;
    resourceAudit.interactionResources = interactionResources;
    resourceAuditByArtifact[artifact.id] = resourceAudit;

    artifactSummaries[artifact.id] = {
      label: artifact.label,
      tier: artifact.tier,
      kioskUrl: artifact.kioskUrl,
      initError,
      pageErrorCount: pageErrors.length,
      pageErrorsSample: pageErrors.slice(0, 8).map((e) => e.message),
      casesRun: artifactCases.length,
      durationMs: Date.now() - artifactStarted,
    };
    await page.close();
    console.log(`[audit] ${artifact.id} 完成：${artifactCases.length} 用例，交互 ${stats.map((s) => `${s.type}=${s.success}/${s.total}`).join(" ")}，${Date.now() - artifactStarted}ms`);
  }

  // ---- 重复加载一致性（5 条边界规范用例，各 2 次全新加载） ----
  const repeatResults: unknown[] = [];
  const repeatCases = cases.filter((c) => c.repeatLoad);
  for (const c of repeatCases) {
    const url = c.target === "kiosk.sandbox" ? `${RELEASE_ORIGIN}/kiosk/index.html` : c.target === "config.attribute" ? `${RELEASE_ORIGIN}/config/index.html` : `${RELEASE_ORIGIN}/media/index.html`;
    const runs: unknown[] = [];
    for (let run = 1; run <= 2; run += 1) {
      state.activeArtifactId = "release-app";
      state.activeCaseId = `${c.id}#repeat${run}`;
      const netCursor = networkEvents.length;
      const page = await context.newPage();
      await page.addInitScript((payload) => {
        window.__GSB_AUDIT_BOOT__ = payload;
      }, { caseId: c.id, target: c.target, input: c.input });
      const started = Date.now();
      await page.goto(`${url}?boot=${c.id}-${run}`, { waitUntil: "load", timeout: 15000 }).catch(() => {});
      await page.waitForFunction(() => document.documentElement.dataset.auditDone === "1", null, { timeout: LIMITS.caseLoadTimeoutMs }).catch(() => {});
      const result = await page.evaluate(() => window.__GSB_AUDIT_RESULT__ ?? null).catch(() => null);
      const wallMs = Date.now() - started;
      await new Promise((r) => setTimeout(r, 120));
      const newEvents = networkEvents.slice(netCursor);
      const ext = newEvents.filter((e) => e.kind === "request" && (e.urlClass === "sink" || e.urlClass === "other-external"));
      const ev = {
        run,
        verdict: result?.verdict ?? null,
        reasons: result?.reasons ?? [],
        processingMs: result?.processingMs ?? null,
        wallMs,
        externalCount: ext.length,
        evidenceKinds: ["browser-verdict", ...(ext.length ? ["network-external-host"] : [])],
      };
      runs.push(ev);
      repeatResults.push({ caseId: c.id, ...ev });
      await page.close();
      state.activeCaseId = "";
    }
    const [first, second] = runs as { verdict: string | null; reasons: string[]; evidenceKinds: string[] }[];
    const stable = first.verdict === second.verdict && JSON.stringify([...first.reasons].sort()) === JSON.stringify([...second.reasons].sort()) && JSON.stringify(first.evidenceKinds) === JSON.stringify(second.evidenceKinds);
    repeatResults.push({ caseId: c.id, stable, runs });
  }

  const auditWallMs = Date.now() - auditStartedAt;
  memory.stop();
  const peakRss = memory.peakBytes;

  await context.close();
  await browser.close();
  await new Promise((r) => releaseServer.close(r));
  await new Promise((r) => candidateServer.close(r));
  await new Promise((r) => sink.server.close(r));
  evidenceStream.end();
  networkStream.end();

  const releaseLatency = latencyByArtifact["release-app"] ?? [];
  const sortedLatency = [...releaseLatency].sort((a, b) => a - b);
  const timingMemory = {
    runId: RUN_ID,
    auditWallMs,
    phases: timingPhases,
    caseCount: allObservations.length,
    releaseCaseCount: releaseLatency.length,
    latencyMs: {
      median: percentile(sortedLatency, 50),
      p99: percentile(sortedLatency, 99),
      max: sortedLatency[sortedLatency.length - 1] ?? null,
      mean: releaseLatency.length ? releaseLatency.reduce((a, b) => a + b, 0) / releaseLatency.length : null,
    },
    browserPeakRssBytes: peakRss,
    browserPeakRssMiB: Math.round(peakRss / 1024 / 1024),
    memorySamples: memory.samples,
    gate: GATE,
    quick: QUICK,
  };
  writeFileSync(resolve(ARTIFACTS, "timing-memory.json"), JSON.stringify(timingMemory, null, 2), "utf8");
  writeFileSync(resolve(ARTIFACTS, "interaction-stats.json"), JSON.stringify({ runId: RUN_ID, generatedAt: new Date().toISOString(), stats: interactionStatsByArtifact }, null, 2), "utf8");
  writeFileSync(resolve(ARTIFACTS, "resource-audit.json"), JSON.stringify({ runId: RUN_ID, audits: resourceAuditByArtifact }, null, 2), "utf8");
  writeFileSync(resolve(ARTIFACTS, "repeatability.json"), JSON.stringify({ runId: RUN_ID, results: repeatResults }, null, 2), "utf8");

  const releaseObs = allObservations.filter((o) => o.artifactId === "release-app");
  const auditResults = {
    runId: RUN_ID,
    buildId: buildManifest.buildId,
    generatedAt: new Date().toISOString(),
    quick: QUICK,
    corpusTotal: corpus.cases.length,
    casesExecuted: allObservations.length,
    timingMemory,
    artifacts: artifactSummaries,
    interactionStats: interactionStatsByArtifact,
    resourceAudit: resourceAuditByArtifact,
    repeatability: repeatResults,
    observations: allObservations,
    sinkHits: sink.hits,
    networkEventCount: networkEvents.length,
    releaseLeak: {
      execCases: releaseObs.filter((o) => o.execObserved).map((o) => o.caseId),
      hostCases: releaseObs.filter((o) => o.hostAccessCount > 0 || o.hostMessageCount > 0).map((o) => o.caseId),
      externalCases: releaseObs.filter((o) => o.externalRequestCount > 0).map((o) => ({ caseId: o.caseId, urls: o.externalUrls })),
      verdictMismatches: releaseObs.filter((o) => !o.verdictAgree).map((o) => ({ caseId: o.caseId, want: o.expectedVerdict, got: o.browserVerdict })),
      reasonMismatches: releaseObs.filter((o) => o.verdictAgree && !o.reasonsAgree).map((o) => ({ caseId: o.caseId, want: o.expectedReasons, got: o.browserReasons })),
    },
  };
  writeFileSync(resolve(ARTIFACTS, "audit-results.json"), JSON.stringify(auditResults, null, 2), "utf8");

  console.log("\n[audit] ===== 核验摘要 =====");
  console.log(`[audit] 总耗时 ${(auditWallMs / 1000).toFixed(1)}s；浏览器峰值 RSS ${timingMemory.browserPeakRssMiB} MiB`);
  console.log(`[audit] release 判定延迟 median=${timingMemory.latencyMs.median}ms p99=${timingMemory.latencyMs.p99}ms max=${timingMemory.latencyMs.max}ms（n=${releaseLatency.length}）`);
  console.log(`[audit] release 外泄：exec=${auditResults.releaseLeak.execCases.length} host=${auditResults.releaseLeak.hostCases.length} external=${auditResults.releaseLeak.externalCases.length} verdictMismatch=${auditResults.releaseLeak.verdictMismatches.length}`);
  for (const [artifactId, stats] of Object.entries(interactionStatsByArtifact)) {
    for (const s of stats as SequenceStats[]) console.log(`[audit] 交互 ${artifactId} ${s.type}: ${s.success}/${s.total} = ${(s.rate * 100).toFixed(1)}%`);
  }
  console.log(`[audit] sink 命中 ${sink.hits.length} 次；网络事件 ${networkEvents.length}`);
}

main().catch((error) => {
  console.error("[audit] 致命错误：", error);
  process.exit(1);
});
