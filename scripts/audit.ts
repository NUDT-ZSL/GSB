import { chromium, type Browser, type BrowserContext, type CDPSession, type Page, type Request } from "playwright";
import { createHash } from "node:crypto";
import { mkdir, readFile } from "node:fs/promises";
import path from "node:path";
import { createWorkbenchServer, type WorkbenchServer, type ServerLogEntry } from "./server";
import observationConfig from "../config/observation-profiles.json";
import { createDataset } from "../src/data/fixture";
import { p95 } from "../src/data/model";
import type { InteractionSample, RouteRole } from "../src/types";
import {
  acceptanceDir,
  projectRoot,
  classifyResource,
  findChromiumLibraryPath,
  prepareChromiumFontConfig,
  quantile,
  sleep,
  BrowserMemorySampler,
  writeJson,
  writeJsonl,
  type MemoryRound
} from "./audit-utils";

interface ProfileConfig {
  id: string;
  label: string;
  bandwidthMbps: number;
  rttMs: number;
  deviceScaleFactor: number;
  viewport: { width: number; height: number };
  colorScheme: "light" | "dark" | "no-preference";
  networkClass: string;
}

interface ObservationConfig {
  seed: number;
  concurrencyTiers: number[];
  memoryRounds: number;
  repeatRuns: number;
  thresholds: Record<string, number>;
  profiles: ProfileConfig[];
  tabRoles: Array<{ role: RouteRole; route: string; label: string }>;
}

const config = observationConfig as ObservationConfig;
const dataset = createDataset(config.seed);
const args = process.argv.slice(2);
const quick = args.includes("--quick");
const optionValue = (name: string): string | undefined => {
  const index = args.indexOf(name);
  return index >= 0 ? args[index + 1] : undefined;
};
const profileFilter = optionValue("--profiles")?.split(",").map((value) => value.trim()).filter(Boolean);
const repeatCount = Number(optionValue("--repeats") ?? (quick ? 1 : config.repeatRuns));
let profiles = config.profiles.filter((profile) => !profileFilter || profileFilter.includes(profile.id));
if (quick && !profileFilter) profiles = config.profiles.slice(0, 1);

interface TabSpec {
  tabId: string;
  role: RouteRole;
  url: string;
}

interface NetworkRecord {
  scenarioId: string;
  tabId: string | null;
  role: RouteRole | null;
  method: string;
  url: string;
  pathname: string;
  canonical: string;
  resourceType: string;
  resourceRole: string;
  status: number | null;
  failed: string | null;
  responseBytes: number | null;
  contentLength: number | null;
  serverRequestId: string | null;
  startedAt: string;
}

interface ResourceEntry {
  name: string;
  initiatorType: string;
  startTime: number;
  responseEnd: number;
  transferSize: number;
  encodedBodySize: number;
  decodedBodySize: number;
}

interface EnrichedResource extends ResourceEntry {
  pathname: string;
  resourceRole: string;
  bytes: number;
  phase: "first-screen" | "interaction" | "post-first-paint";
}

interface ReadinessInspection {
  ready: boolean;
  missing: string[];
  batchId: string | null;
  attribution: string | null;
  itemCountText: string | null;
  itemCount: number;
  itemRowCount: number;
  dockRowCount: number;
  buildId: string | null;
  overviewBottom: number | null;
  viewportHeight: number;
  viewportWidth: number;
  dpr: number;
}

interface BatchDomCheck {
  target: string;
  batchId: string | null;
  count: number;
  empty: boolean;
  itemRows: number;
  dockRows: number;
  overviewReady: string | null;
}

interface TraceDomCheck {
  requested: string;
  packageId: string | null;
  count: number;
  seqOrder: number[];
  firstTime: string | null;
  error: string | null;
}

interface DockDomCheck {
  output: string | null;
  state: string | null;
  rows: number;
}

interface TabInteractionChecks {
  batchChecks: BatchDomCheck[];
  traceChecks: TraceDomCheck[];
  dockCheck: DockDomCheck | null;
}

interface TabMetric {
  tabId: string;
  role: RouteRole;
  firstReadableMs: number | null;
  readinessPass: boolean;
  missing: string[];
  batchId: string | null;
  expectedBatchId: string;
  contentMatches: boolean;
  itemCount: number;
  expectedItemCount: number;
  dockCount: number;
  expectedDockCount: number;
  buildId: string | null;
  firstScreenBytes: number;
  afterFirstScreenBytes: number;
  forbiddenFirstScreen: EnrichedResource[];
  resources: EnrichedResource[];
  samples: InteractionSample[];
  consoleErrors: string[];
  pageErrors: string[];
}

interface SharedAttribution {
  resourceRole: string;
  pathname: string;
  requestCount: number;
  sourceTabs: string[];
  sourceRoles: RouteRole[];
  totalBytes: number;
  duplicateRequestCount: number;
  duplicateRequestRatio: number;
  duplicateByteRatio: number;
  entries: Array<{ tabId: string; role: RouteRole; startTime: number; bytes: number; transferSize: number }>;
}

interface InteractionStats {
  count: number;
  p95Ms: number;
  medianMs: number;
  maxMs: number;
  passP95: boolean;
  passMax: boolean;
}

interface ScenarioResult {
  scenarioId: string;
  profileId: string;
  tier: number;
  repeatIndex: number;
  startedAt: string;
  durationMs: number;
  tabCount: number;
  tabMetrics: TabMetric[];
  sharedAttribution: SharedAttribution[];
  duplicateRequestRatio: number;
  duplicateByteRatio: number;
  firstReadableMaxMs: number;
  firstReadableP95Ms: number;
  firstReadablePass: boolean;
  forbiddenFirstScreenCount: number;
  interactionStats: Record<"batch-switch" | "track-query" | "dock-refresh" | "core-interaction", InteractionStats>;
  functionalPass: boolean;
  functionalDetails: string[];
  conflicts: Array<Record<string, unknown>>;
  conflictDetection: Record<string, unknown>;
  networkFailureCount: number;
  consoleErrorCount: number;
  chartReadyTabCount: number;
  pass: boolean;
  failures: string[];
  memory?: MemorySummary;
}

interface MemorySummary {
  rounds: MemoryRound[];
  peakRssMiB: number;
  thresholdMiB: number;
  peakPass: boolean;
  growthAfterThirdMiB: number;
  lateSlopeMiBPerRound: number;
  convergencePass: boolean;
  convergenceRule: string;
}

interface WaveResult {
  scenarioId: string;
  specs: TabSpec[];
  pages: Page[];
  observations: TabMetric[];
  networkRecords: NetworkRecord[];
  interactionChecksByTab: Map<string, TabInteractionChecks>;
  consoleErrorsByTab: Map<string, string[]>;
  pageErrorsByTab: Map<string, string[]>;
  chartReadyByTab: Map<string, boolean>;
  startedAt: number;
}

const allNetworkRecords: NetworkRecord[] = [];
const allTabMetrics: TabMetric[] = [];
const allSamples: InteractionSample[] = [];
const allMemoryRounds: MemoryRound[] = [];
let buildAttestation: Record<string, unknown> = {};

const browserLaunchArgs = [
  "--no-sandbox",
  "--disable-dev-shm-usage",
  "--no-proxy-server",
  "--disable-gpu",
  "--disable-software-rasterizer",
  "--process-per-site",
  "--disable-background-timer-throttling",
  "--disable-renderer-backgrounding",
  "--disable-backgrounding-occluded-windows",
  "--disable-features=BackForwardCache,Translate,OptimizationHints"
];

class ContextNetworkCollector {
  readonly records: NetworkRecord[] = [];
  private readonly requestRecords = new Map<Request, NetworkRecord>();
  private activeScenarioId = "";
  private metaByPage = new Map<Page, { tabId: string; role: RouteRole }>();

  constructor(private readonly context: BrowserContext) {
    context.on("request", (request) => this.handleRequest(request));
    context.on("response", (response) => this.handleResponse(response));
    context.on("requestfailed", (request) => this.handleFailed(request));
  }

  beginWave(scenarioId: string, metaByPage: Map<Page, { tabId: string; role: RouteRole }>): void {
    this.activeScenarioId = scenarioId;
    this.metaByPage = metaByPage;
  }

  private handleRequest(request: Request): void {
    const url = request.url();
    if (!url.startsWith("http")) return;
    const page = request.frame()?.page?.() ?? null;
    const meta = page ? this.metaByPage.get(page) : undefined;
    const pathname = new URL(url).pathname;
    const record: NetworkRecord = {
      scenarioId: this.activeScenarioId,
      tabId: meta?.tabId ?? null,
      role: meta?.role ?? null,
      method: request.method(),
      url,
      pathname,
      canonical: pathname,
      resourceType: request.resourceType(),
      resourceRole: classifyResource(url, request.resourceType()),
      status: null,
      failed: null,
      responseBytes: null,
      contentLength: null,
      serverRequestId: null,
      startedAt: new Date().toISOString()
    };
    this.records.push(record);
    allNetworkRecords.push(record);
    this.requestRecords.set(request, record);
  }

  private async handleResponse(response: import("playwright").Response): Promise<void> {
    const record = this.requestRecords.get(response.request());
    if (!record) return;
    record.status = response.status();
    const headers = response.headers();
    record.serverRequestId = headers["x-request-id"] ?? null;
    record.contentLength = Number(headers["content-length"] ?? 0) || null;
    try {
      const body = await response.body();
      record.responseBytes = body.length;
    } catch {
      // Body may already be unavailable for some cached/navigation responses.
    }
  }

  private handleFailed(request: Request): void {
    const record = this.requestRecords.get(request);
    if (record) record.failed = request.failure()?.errorText ?? "request-failed";
  }
}

async function launchBrowser(): Promise<Browser> {
  const libraryPath = findChromiumLibraryPath();
  const env: Record<string, string | undefined> = { ...process.env };
  if (libraryPath) {
    env.LD_LIBRARY_PATH = `${libraryPath}${path.delimiter}${process.env.LD_LIBRARY_PATH ?? ""}`;
  }
  const fontConfig = await prepareChromiumFontConfig();
  if (fontConfig) env.FONTCONFIG_FILE = fontConfig;
  return chromium.launch({
    headless: true,
    env,
    args: browserLaunchArgs
  });
}

function getBrowserPid(browser: Browser): number | null {
  const browserWithProcess = browser as unknown as { process?: () => { pid?: number } | null };
  return browserWithProcess.process?.()?.pid ?? null;
}

async function attestBuild(server: WorkbenchServer): Promise<Record<string, unknown>> {
  const buildInfoPath = path.join(projectRoot, "dist", "build-info.json");
  const buildInfo = JSON.parse(await readFile(buildInfoPath, "utf8")) as {
    buildId: string;
    sourceFingerprint: string;
    artifactFingerprint: string;
    files: Array<{ path: string; sha256: string; bytes: number }>;
  };
  const fileChecks = await Promise.all(
    buildInfo.files.map(async (file) => {
      const buffer = await readFile(path.join(projectRoot, "dist", file.path));
      const sha256 = createHash("sha256").update(buffer).digest("hex");
      return { path: file.path, expectedSha256: file.sha256, actualSha256: sha256, bytes: buffer.length, matches: sha256 === file.sha256 && buffer.length === file.bytes };
    })
  );
  const served = await fetch(`${server.baseUrl}/api/build-info`);
  const servedBuild = (await served.json()) as { buildId: string; sourceFingerprint: string };
  const documentResponse = await fetch(`${server.baseUrl}/`);
  const documentText = await documentResponse.text();
  const servedBuildIdHeader = documentResponse.headers.get("x-build-id");
  const referencedAssets = [...documentText.matchAll(/\/assets\/([^"']+\.(?:js|css))/g)].map((match) => `assets/${match[1]}`);
  const assetChecks = referencedAssets.map((assetPath) => ({
    assetPath,
    listed: buildInfo.files.some((file) => file.path === assetPath),
    servedByBuild: servedBuild.buildId === buildInfo.buildId
  }));
  const generatedSource = await readFile(path.join(projectRoot, "src", "build-info.generated.ts"), "utf8");
  const generatedBuildId = generatedSource.match(/BUILD_ID = "([^"]+)"/)?.[1] ?? null;
  const passed =
    fileChecks.every((check) => check.matches) &&
    served.ok &&
    servedBuild.buildId === buildInfo.buildId &&
    servedBuildIdHeader === buildInfo.buildId &&
    generatedBuildId === buildInfo.buildId &&
    assetChecks.every((check) => check.listed);
  return {
    passed,
    buildId: buildInfo.buildId,
    sourceFingerprint: buildInfo.sourceFingerprint,
    artifactFingerprint: buildInfo.artifactFingerprint,
    servedBaseUrl: server.baseUrl,
    servedBuildIdHeader,
    servedBuildId: servedBuild.buildId,
    generatedBuildId,
    artifactFileCount: buildInfo.files.length,
    verifiedFileCount: fileChecks.length,
    mismatchedFiles: fileChecks.filter((check) => !check.matches).map((check) => check.path),
    referencedAssets,
    assetChecks,
    hostingMapping: {
      engineeringRoot: projectRoot,
      builtDirectory: "dist",
      entryDocument: "dist/index.html",
      staticHost: `${server.baseUrl}/`,
      buildManifest: "dist/build-info.json",
      serverEntry: "scripts/server.ts"
    }
  };
}

function buildSpecs(profile: ProfileConfig, tier: number, repeatIndex: number, scenarioId: string, server: WorkbenchServer): TabSpec[] {
  return Array.from({ length: tier }, (_, index) => {
    const role = config.tabRoles[index % config.tabRoles.length].role;
    const tabId = `${profile.id}-r${repeatIndex}-t${tier}-${index + 1}-${role}`;
    return {
      tabId,
      role,
      url: `${server.baseUrl}/?tabId=${encodeURIComponent(tabId)}&scenario=${encodeURIComponent(scenarioId)}&repeat=${repeatIndex}#/${role}`
    };
  });
}

async function waitForFirstReadable(page: Page): Promise<number | null> {
  const deadline = Date.now() + 3200;
  while (Date.now() < deadline) {
    const value = await page.evaluate(() => window.__WORKBENCH_AUDIT__?.firstReadableMs ?? null);
    if (typeof value === "number" && value > 0) return value;
    await sleep(40);
  }
  return null;
}

async function inspectReadiness(page: Page): Promise<ReadinessInspection> {
  return page.evaluate(() => {
    const text = (selector: string): string | null => document.querySelector(selector)?.textContent?.trim() ?? null;
    const rect = (element: Element | null) => {
      if (!element) return null;
      const bounds = element.getBoundingClientRect();
      return { x: bounds.x, y: bounds.y, top: bounds.top, bottom: bounds.bottom, width: bounds.width, height: bounds.height };
    };
    const overview = document.querySelector('[data-testid="critical-overview"]');
    const dockRows = [...document.querySelectorAll('[data-testid="dock-zone-row"]')];
    const itemRows = document.querySelectorAll('[data-testid="batch-item-row"]').length;
    const itemCountText = text('[data-testid="item-count"]');
    const itemCount = Number(itemCountText?.match(/\d+/)?.[0] ?? -1);
    const missing: string[] = [];
    if (overview?.getAttribute("data-ready") !== "true") missing.push("overview-ready");
    if (!text('[data-testid="batch-id"]')) missing.push("batch-id");
    const attribution = text('[data-testid="batch-attribution"]');
    if (!attribution || attribution.length < 12) missing.push("batch-attribution");
    if (itemCount < 0) missing.push("item-count");
    if (itemCount === 0 && !document.querySelector('[data-testid="empty-batch-state"]')) missing.push("empty-state");
    if (itemCount > 0 && itemRows === 0) missing.push("item-rows");
    if (dockRows.length === 0) missing.push("dock-rows");
    const buildId = text('[data-testid="build-id"]');
    if (!buildId || buildId === "local-dev") missing.push("build-id");
    const overviewRect = rect(overview);
    if (overviewRect && overviewRect.bottom > window.innerHeight + 4) missing.push("critical-overview-below-fold");
    return {
      ready: missing.length === 0,
      missing,
      batchId: text('[data-testid="batch-id"]'),
      attribution,
      itemCountText,
      itemCount: Number.isFinite(itemCount) ? itemCount : 0,
      itemRowCount: itemRows,
      dockRowCount: dockRows.length,
      buildId,
      overviewBottom: overviewRect?.bottom ?? null,
      viewportHeight: window.innerHeight,
      viewportWidth: window.innerWidth,
      dpr: window.devicePixelRatio
    };
  });
}

async function sampleCount(page: Page): Promise<number> {
  return page.evaluate(() => window.__WORKBENCH_AUDIT__?.samples.length ?? 0);
}

async function waitForNewSample(page: Page, before: number): Promise<InteractionSample | null> {
  await page.waitForFunction((count) => (window.__WORKBENCH_AUDIT__?.samples.length ?? 0) >= count, before + 1, { timeout: 4000 }).catch(() => undefined);
  const hook = await page.evaluate(() => window.__WORKBENCH_AUDIT__);
  return hook?.samples.at(-1) ?? null;
}

async function inspectBatchDom(page: Page, target: string): Promise<BatchDomCheck> {
  return page.evaluate((batchTarget) => {
    const text = (selector: string) => document.querySelector(selector)?.textContent?.trim() ?? null;
    return {
      target: batchTarget,
      batchId: text('[data-testid="batch-id"]'),
      count: Number(text('[data-testid="item-count"]')?.match(/\d+/)?.[0] ?? -1),
      empty: Boolean(document.querySelector('[data-testid="empty-batch-state"]')),
      itemRows: document.querySelectorAll('[data-testid="batch-item-row"]').length,
      dockRows: document.querySelectorAll('[data-testid="dock-zone-row"]').length,
      overviewReady: document.querySelector('[data-testid="critical-overview"]')?.getAttribute("data-ready") ?? null
    };
  }, target);
}

async function inspectTraceDom(page: Page, requested: string): Promise<TraceDomCheck> {
  return page.evaluate((packageId) => {
    const events = [...document.querySelectorAll<HTMLElement>('[data-testid="trace-event"]')];
    return {
      requested: packageId,
      packageId: document.querySelector('[data-testid="track-result-package"]')?.textContent?.trim() ?? null,
      count: events.length,
      seqOrder: events.map((event) => Number(event.getAttribute("data-seq"))),
      firstTime: events[0]?.querySelector(".timeline-time")?.textContent?.trim() ?? null,
      error: document.querySelector('[data-testid="track-error"]')?.textContent?.trim() ?? null
    };
  }, requested);
}

async function inspectDockDom(page: Page): Promise<DockDomCheck> {
  return page.evaluate(() => ({
    output: document.querySelector('[data-testid="dock-refresh-output"]')?.textContent?.trim() ?? null,
    state: document.querySelector("#dock-refresh-state")?.textContent?.trim() ?? null,
    rows: document.querySelectorAll('[data-testid="dock-refresh-row"]').length
  }));
}

async function runTabInteractions(page: Page): Promise<TabInteractionChecks> {
  const batchTargets = [
    dataset.boundaries.emptyBatchIds[0],
    dataset.boundaries.duplicateBatchPairs[0].batchIds[0],
    dataset.boundaries.emptyBatchIds[1],
    dataset.boundaries.duplicateBatchPairs[1].batchIds[1],
    dataset.boundaries.defaultBatchId
  ];
  const batchChecks: BatchDomCheck[] = [];
  const select = page.locator('[data-testid="batch-select"]');
  for (const target of batchTargets) {
    const before = await sampleCount(page);
    await select.selectOption(target);
    await waitForNewSample(page, before);
    batchChecks.push(await inspectBatchDom(page, target));
  }

  await page.evaluate(() => {
    window.location.hash = "#/track";
  });
  await page.waitForSelector('[data-testid="track-package-input"]', { timeout: 4000 });
  const tracePackages = [
    dataset.boundaries.tieTimestampPackageId,
    dataset.boundaries.duplicatePackageIds[1],
    "PKG-00001",
    dataset.boundaries.tieTimestampPackageId
  ];
  const traceChecks: TraceDomCheck[] = [];
  for (const packageId of tracePackages) {
    const before = await sampleCount(page);
    await page.fill('[data-testid="track-package-input"]', packageId);
    await page.click('[data-testid="track-search"]');
    await waitForNewSample(page, before);
    traceChecks.push(await inspectTraceDom(page, packageId));
  }

  await page.evaluate(() => {
    window.location.hash = "#/dock";
  });
  await page.waitForSelector('[data-testid="dock-refresh"]', { timeout: 4000 });
  const beforeDock = await sampleCount(page);
  await page.click('[data-testid="dock-refresh"]');
  await waitForNewSample(page, beforeDock);
  const dockCheck = await inspectDockDom(page);

  return { batchChecks, traceChecks, dockCheck };
}

async function runWave(options: {
  context: BrowserContext;
  collector: ContextNetworkCollector;
  server: WorkbenchServer;
  profile: ProfileConfig;
  tier: number;
  repeatIndex: number;
  scenarioId: string;
  interact: boolean;
}): Promise<WaveResult> {
  const { context, collector, server, profile, tier, repeatIndex, scenarioId, interact } = options;
  const specs = buildSpecs(profile, tier, repeatIndex, scenarioId, server);
  const pages: Page[] = [];
  const metaByPage = new Map<Page, { tabId: string; role: RouteRole }>();
  const consoleErrorsByTab = new Map<string, string[]>();
  const pageErrorsByTab = new Map<string, string[]>();
  const chartReadyByTab = new Map<string, boolean>();
  const interactionChecksByTab = new Map<string, TabInteractionChecks>();

  for (const spec of specs) {
    const page = await context.newPage();
    pages.push(page);
    metaByPage.set(page, { tabId: spec.tabId, role: spec.role });
    consoleErrorsByTab.set(spec.tabId, []);
    pageErrorsByTab.set(spec.tabId, []);
    page.on("console", (message) => {
      if (message.type() === "error") consoleErrorsByTab.get(spec.tabId)?.push(message.text());
    });
    page.on("pageerror", (error) => {
      pageErrorsByTab.get(spec.tabId)?.push(error.stack ?? error.message);
    });
  }
  collector.beginWave(scenarioId, metaByPage);
  const startedAt = Date.now();

  await Promise.all(
    pages.map(async (page, index) => {
      await page.goto(specs[index].url, { waitUntil: "commit", timeout: 15000 });
    })
  );

  const readiness: ReadinessInspection[] = [];
  const firstReadable: Array<number | null> = [];
  for (let index = 0; index < pages.length; index += 1) {
    const first = await waitForFirstReadable(pages[index]);
    firstReadable.push(first);
    readiness.push(await inspectReadiness(pages[index]));
  }

  await Promise.all(
    specs.map(async (spec, index) => {
      if (spec.role !== "dashboard") return;
      const ready = await pages[index]
        .waitForSelector('[data-testid="chart-frame"][data-chart-ready="true"]', { timeout: 7000 })
        .then(() => true)
        .catch(() => false);
      chartReadyByTab.set(spec.tabId, ready);
    })
  );

  if (interact) {
    const checks = await Promise.all(
      pages.map(async (page, index) => {
        const checks = await runTabInteractions(page);
        interactionChecksByTab.set(specs[index].tabId, checks);
        return checks;
      })
    );
    void checks;
  }

  await Promise.all(pages.map((page) => page.waitForLoadState("networkidle", { timeout: 5000 }).catch(() => undefined)));
  await sleep(600);

  const observations: TabMetric[] = [];
  for (let index = 0; index < pages.length; index += 1) {
    const page = pages[index];
    const spec = specs[index];
    const hook = (await page.evaluate(() => window.__WORKBENCH_AUDIT__ ?? null)) as {
      firstReadableMs: number | null;
      samples: InteractionSample[];
    } | null;
    const rawResources = await page.evaluate(() => {
      const resources = performance.getEntriesByType("resource").map((entry) => {
        const resource = entry as PerformanceResourceTiming;
        return {
          name: resource.name,
          initiatorType: resource.initiatorType,
          startTime: resource.startTime,
          responseEnd: resource.responseEnd,
          transferSize: resource.transferSize,
          encodedBodySize: resource.encodedBodySize,
          decodedBodySize: resource.decodedBodySize
        };
      });
      const navigation = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
      if (navigation) {
        resources.push({
          name: navigation.name,
          initiatorType: "navigation",
          startTime: navigation.startTime,
          responseEnd: navigation.responseEnd,
          transferSize: navigation.transferSize,
          encodedBodySize: navigation.encodedBodySize,
          decodedBodySize: navigation.decodedBodySize
        });
      }
      return resources;
    });
    const first = hook?.firstReadableMs ?? firstReadable[index] ?? null;
    const enriched: EnrichedResource[] = rawResources.map((entry) => {
      const pathname = new URL(entry.name).pathname;
      const resourceRole = classifyResource(entry.name, entry.initiatorType);
      const bytes = entry.transferSize > 0 ? entry.transferSize : entry.encodedBodySize;
      const phase: EnrichedResource["phase"] =
        first !== null && entry.startTime <= first + 50
          ? "first-screen"
          : resourceRole === "trajectory-result" || resourceRole === "api-dock-refresh"
            ? "interaction"
            : "post-first-paint";
      return { ...entry, pathname, resourceRole, bytes, phase };
    });
    const expectedBatch = dataset.boundaries.defaultBatchId;
    const expectedBatchData = dataset.batches.find((batch) => batch.batchId === expectedBatch)!;
    const readinessInspection = readiness[index];
    const contentMatches =
      readinessInspection.batchId === expectedBatch &&
      readinessInspection.itemCount === expectedBatchData.items.length &&
      readinessInspection.dockRowCount === expectedBatchData.dockStatus.length &&
      (readinessInspection.attribution ?? "").includes(expectedBatchData.attribution.centerName);
    const forbiddenFirstScreen = enriched.filter(
      (resource) =>
        (resource.resourceRole === "trajectory-result" || resource.resourceRole === "shared-chart-resource") &&
        first !== null &&
        resource.startTime < first
    );
    const samples = hook?.samples ?? [];
    allSamples.push(...samples);
    const observation: TabMetric = {
      tabId: spec.tabId,
      role: spec.role,
      firstReadableMs: hook?.firstReadableMs ?? first,
      readinessPass: readinessInspection.ready,
      missing: readinessInspection.missing,
      batchId: readinessInspection.batchId,
      expectedBatchId: expectedBatch,
      contentMatches,
      itemCount: readinessInspection.itemCount,
      expectedItemCount: expectedBatchData.items.length,
      dockCount: readinessInspection.dockRowCount,
      expectedDockCount: expectedBatchData.dockStatus.length,
      buildId: readinessInspection.buildId,
      firstScreenBytes: enriched.filter((resource) => resource.phase === "first-screen").reduce((sum, resource) => sum + resource.bytes, 0),
      afterFirstScreenBytes: enriched.filter((resource) => resource.phase !== "first-screen").reduce((sum, resource) => sum + resource.bytes, 0),
      forbiddenFirstScreen,
      resources: enriched,
      samples,
      consoleErrors: consoleErrorsByTab.get(spec.tabId) ?? [],
      pageErrors: pageErrorsByTab.get(spec.tabId) ?? []
    };
    observations.push(observation);
    allTabMetrics.push(observation);
  }

  return {
    scenarioId,
    specs,
    pages,
    observations,
    networkRecords: collector.records.filter((record) => record.scenarioId === scenarioId),
    interactionChecksByTab,
    consoleErrorsByTab,
    pageErrorsByTab,
    chartReadyByTab,
    startedAt
  };
}

function stats(values: number[], thresholdP95: number, thresholdMax: number): InteractionStats {
  return {
    count: values.length,
    p95Ms: p95(values),
    medianMs: quantile(values, 0.5),
    maxMs: values.length ? Math.max(...values) : 0,
    passP95: p95(values) <= thresholdP95,
    passMax: values.length ? Math.max(...values) <= thresholdMax : false
  };
}

function buildSharedAttribution(observations: TabMetric[]): SharedAttribution[] {
  const roles = ["shared-batch-core", "shared-chart-resource"];
  return roles.map((resourceRole) => {
    const entries = observations.flatMap((observation) =>
      observation.resources
        .filter((resource) => resource.resourceRole === resourceRole)
        .map((resource) => ({
          tabId: observation.tabId,
          role: observation.role,
          startTime: resource.startTime,
          bytes: resource.bytes,
          transferSize: resource.transferSize,
          pathname: resource.pathname
        }))
    );
    const groups = new Map<string, typeof entries>();
    for (const entry of entries) {
      const group = groups.get(entry.pathname) ?? [];
      group.push(entry);
      groups.set(entry.pathname, group);
    }
    let duplicateRequestCount = 0;
    let duplicateBytes = 0;
    for (const group of groups.values()) {
      duplicateRequestCount += Math.max(0, group.length - 1);
      duplicateBytes += group.slice(1).reduce((sum, entry) => sum + entry.bytes, 0);
    }
    const totalBytes = entries.reduce((sum, entry) => sum + entry.bytes, 0);
    return {
      resourceRole,
      pathname: [...groups.keys()].join(", "),
      requestCount: entries.length,
      sourceTabs: [...new Set(entries.map((entry) => entry.tabId))],
      sourceRoles: [...new Set(entries.map((entry) => entry.role))],
      totalBytes,
      duplicateRequestCount,
      duplicateRequestRatio: entries.length ? duplicateRequestCount / entries.length : 1,
      duplicateByteRatio: totalBytes ? duplicateBytes / totalBytes : 1,
      entries: entries.map(({ tabId, role, startTime, bytes, transferSize }) => ({ tabId, role, startTime, bytes, transferSize }))
    };
  });
}

function evaluateFunctional(wave: WaveResult): { pass: boolean; details: string[] } {
  const details: string[] = [];
  let pass = true;
  for (const spec of wave.specs) {
    const checks = wave.interactionChecksByTab.get(spec.tabId);
    const metric = wave.observations.find((observation) => observation.tabId === spec.tabId);
    if (!checks || !metric) {
      pass = false;
      details.push(`${spec.tabId}: 缺少交互记录`);
      continue;
    }
    for (const check of checks.batchChecks) {
      const expected = dataset.batches.find((batch) => batch.batchId === check.target);
      const ok =
        check.batchId === check.target &&
        Boolean(expected) &&
        check.count === (expected?.items.length ?? -1) &&
        check.dockRows === (expected?.dockStatus.length ?? -1) &&
        (check.target === dataset.boundaries.emptyBatchIds[0] || check.target === dataset.boundaries.emptyBatchIds[1] ? check.empty : !check.empty);
      if (!ok) {
        pass = false;
        details.push(`${spec.tabId}: 批次切换 ${check.target} 与输入不一致 ${JSON.stringify(check)}`);
      }
    }
    for (const check of checks.traceChecks) {
      const expectedEvents = dataset.traces[check.requested] ?? [];
      const expectedSeq = expectedEvents.map((event) => event.seq);
      const ok =
        check.packageId === check.requested &&
        check.count === expectedEvents.length &&
        JSON.stringify(check.seqOrder) === JSON.stringify(expectedSeq) &&
        !check.error;
      if (!ok) {
        pass = false;
        details.push(`${spec.tabId}: 轨迹 ${check.requested} 结果/排序不一致 actual=${JSON.stringify(check.seqOrder)} expected=${JSON.stringify(expectedSeq)} error=${check.error}`);
      }
      if (check.requested === dataset.boundaries.tieTimestampPackageId) {
        const tiePositions = check.seqOrder.slice(0, 2);
        if (JSON.stringify(tiePositions) !== JSON.stringify(dataset.boundaries.tieEventSeqsDescending)) {
          pass = false;
          details.push(`${spec.tabId}: 并列时间戳顺序错误 ${JSON.stringify(tiePositions)}`);
        }
      }
    }
    const dock = checks.dockCheck;
    if (!dock || dock.rows !== 6 || !dock.output?.includes("逐字段一致")) {
      pass = false;
      details.push(`${spec.tabId}: 装卸刷新未返回一致结果 ${JSON.stringify(dock)}`);
    }
    for (const error of metric.consoleErrors) {
      if (!error.includes("favicon")) {
        pass = false;
        details.push(`${spec.tabId}: console.error ${error}`);
      }
    }
    for (const error of metric.pageErrors) {
      pass = false;
      details.push(`${spec.tabId}: pageerror ${error}`);
    }
  }
  const failedRequests = wave.networkRecords.filter((record) => record.failed || (record.status !== null && record.status >= 400));
  if (failedRequests.length > 0) {
    pass = false;
    details.push(`网络失败/4xx/5xx ${failedRequests.length} 条: ${failedRequests.map((record) => `${record.url} ${record.failed ?? record.status}`).join("; ")}`);
  }
  return { pass, details };
}

function summarizeMemory(rounds: MemoryRound[]): MemorySummary {
  const peaks = rounds.map((round) => round.peakRssMiB);
  const peak = Math.max(...peaks);
  const growthAfterThird = rounds.length >= 6 ? rounds[5].peakRssMiB - rounds[2].peakRssMiB : Number.POSITIVE_INFINITY;
  const latePoints = rounds.slice(2).map((round, index) => ({ x: index, y: round.peakRssMiB }));
  const meanX = latePoints.reduce((sum, point) => sum + point.x, 0) / latePoints.length;
  const meanY = latePoints.reduce((sum, point) => sum + point.y, 0) / latePoints.length;
  const numerator = latePoints.reduce((sum, point) => sum + (point.x - meanX) * (point.y - meanY), 0);
  const denominator = latePoints.reduce((sum, point) => sum + (point.x - meanX) ** 2, 0);
  const slope = denominator === 0 ? 0 : numerator / denominator;
  const threshold = config.thresholds.browserProcessPeakMiB;
  const convergencePass = Number.isFinite(growthAfterThird) && growthAfterThird <= config.thresholds.memoryConvergenceGrowthMiB && slope <= 20;
  return {
    rounds,
    peakRssMiB: peak,
    thresholdMiB: threshold,
    peakPass: peak <= threshold,
    growthAfterThirdMiB: growthAfterThird,
    lateSlopeMiBPerRound: slope,
    convergencePass,
    convergenceRule: "第4-6轮相对第3轮峰值增长 <= 64 MiB，且第3-6轮线性斜率 <= 20 MiB/轮"
  };
}

function buildScenarioResult(wave: WaveResult, profile: ProfileConfig, tier: number, repeatIndex: number, startedAt: number, memory?: MemorySummary): ScenarioResult {
  const threshold = config.thresholds;
  const tabMetrics = wave.observations;
  const firstValues = tabMetrics.map((tab) => tab.firstReadableMs).filter((value): value is number => value !== null);
  const firstReadableMaxMs = firstValues.length ? Math.max(...firstValues) : Number.POSITIVE_INFINITY;
  const firstReadableP95Ms = p95(firstValues);
  const firstReadablePass = tabMetrics.length === wave.specs.length && firstValues.length === wave.specs.length && firstReadableMaxMs <= threshold.firstReadableMs;
  const sharedAttribution = buildSharedAttribution(tabMetrics);
  const sharedRequestEntries = sharedAttribution.flatMap((item) => item.entries);
  const duplicateRequestCount = sharedAttribution.reduce((sum, item) => sum + item.duplicateRequestCount, 0);
  const duplicateRequestRatio = sharedRequestEntries.length ? duplicateRequestCount / sharedRequestEntries.length : 1;
  const duplicateByteRatio = sharedAttribution.reduce((sum, item) => sum + item.duplicateByteRatio * item.totalBytes, 0) / Math.max(1, sharedAttribution.reduce((sum, item) => sum + item.totalBytes, 0));
  const forbiddenCount = tabMetrics.reduce((sum, tab) => sum + tab.forbiddenFirstScreen.length, 0);
  const samples = tabMetrics.flatMap((tab) => tab.samples);
  const interactionStats = {
    "batch-switch": stats(samples.filter((sample) => sample.kind === "batch-switch").map((sample) => sample.durationMs), threshold.interactionP95Ms, threshold.interactionMaxMs),
    "track-query": stats(samples.filter((sample) => sample.kind === "track-query").map((sample) => sample.durationMs), threshold.interactionP95Ms, threshold.interactionMaxMs),
    "dock-refresh": stats(samples.filter((sample) => sample.kind === "dock-refresh").map((sample) => sample.durationMs), threshold.interactionP95Ms, threshold.interactionMaxMs),
    "core-interaction": stats(samples.filter((sample) => sample.kind === "batch-switch" || sample.kind === "track-query").map((sample) => sample.durationMs), threshold.interactionP95Ms, threshold.interactionMaxMs)
  };
  const functional = evaluateFunctional(wave);
  const duplicatePass = duplicateRequestRatio <= threshold.sharedDuplicateRequestRatio && duplicateByteRatio <= threshold.sharedDuplicateRequestRatio;
  const interactionPass = interactionStats["batch-switch"].passP95 && interactionStats["batch-switch"].passMax && interactionStats["track-query"].passP95 && interactionStats["track-query"].passMax && interactionStats["core-interaction"].passP95 && interactionStats["core-interaction"].passMax;
  const chartReadyCount = [...wave.chartReadyByTab.values()].filter(Boolean).length;
  const dashboardCount = wave.specs.filter((spec) => spec.role === "dashboard").length;
  const chartPass = chartReadyCount === dashboardCount;
  const networkFailureCount = wave.networkRecords.filter((record) => record.failed || (record.status !== null && record.status >= 400)).length;
  const consoleErrorCount = [...wave.consoleErrorsByTab.values()].flat().filter((error) => !error.includes("favicon")).length + [...wave.pageErrorsByTab.values()].flat().length;
  const conflicts = sharedAttribution
    .filter((item) => item.requestCount > 1 && item.duplicateRequestCount > 0)
    .map((item) => ({
      type: "duplicate-shared-resource-request",
      resourceRole: item.resourceRole,
      pathname: item.pathname,
      sourceTabs: item.sourceTabs,
      requestCount: item.requestCount,
      duplicateRequestRatio: item.duplicateRequestRatio,
      blocksFirstScreen: false,
      explanation: "同一会话内协作 Broker 应只发起一次共享请求；该组若出现说明协调失效，需按标签归属整改。"
    }));
  const failures: string[] = [];
  if (!firstReadablePass) failures.push(`首屏可读 max=${firstReadableMaxMs.toFixed(1)}ms 超过 ${threshold.firstReadableMs}ms 或探针缺失`);
  if (forbiddenCount > 0) failures.push(`首屏包含轨迹/图表资源 ${forbiddenCount} 条`);
  if (!duplicatePass) failures.push(`共享重复比例 request=${duplicateRequestRatio.toFixed(4)} byte=${duplicateByteRatio.toFixed(4)} 超过 ${threshold.sharedDuplicateRequestRatio}`);
  if (!interactionPass) failures.push(`交互延迟未达标 ${JSON.stringify({ batch: interactionStats["batch-switch"], track: interactionStats["track-query"], core: interactionStats["core-interaction"] })}`);
  if (!functional.pass) failures.push(...functional.details);
  if (!chartPass) failures.push(`图表后置加载未全部完成 ${chartReadyCount}/${dashboardCount}`);
  if (networkFailureCount > 0) failures.push(`网络失败 ${networkFailureCount} 条`);
  if (consoleErrorCount > 0) failures.push(`浏览器错误 ${consoleErrorCount} 条`);
  if (memory && (!memory.peakPass || !memory.convergencePass)) failures.push(`内存未达标 peak=${memory.peakRssMiB.toFixed(1)}MiB convergence=${memory.convergencePass}`);

  return {
    scenarioId: wave.scenarioId,
    profileId: profile.id,
    tier,
    repeatIndex,
    startedAt: new Date(startedAt).toISOString(),
    durationMs: Date.now() - startedAt,
    tabCount: wave.specs.length,
    tabMetrics,
    sharedAttribution,
    duplicateRequestRatio,
    duplicateByteRatio,
    firstReadableMaxMs: Number.isFinite(firstReadableMaxMs) ? firstReadableMaxMs : -1,
    firstReadableP95Ms,
    firstReadablePass,
    forbiddenFirstScreenCount: forbiddenCount,
    interactionStats,
    functionalPass: functional.pass,
    functionalDetails: functional.details,
    conflicts,
    conflictDetection: {
      rule: "同一 canonical 共享资源在同轮多标签网络记录中被请求多次即列为冲突；普通应用壳重叠不计为共享重复。",
      sharedResourceGroups: sharedAttribution.length,
      duplicateConflictGroups: conflicts.length,
      overlapAttributionAvailable: true,
      note: "每条资源均在 network-ledger.jsonl 与 tab-observations.jsonl 中按 tabId、URL、phase、时间和字节归属。"
    },
    networkFailureCount,
    consoleErrorCount,
    chartReadyTabCount: chartReadyCount,
    pass: failures.length === 0,
    failures,
    memory
  };
}

async function captureWaveScreenshots(wave: WaveResult, prefix: string): Promise<void> {
  const screenshotDir = path.join(acceptanceDir, "screenshots");
  await mkdir(screenshotDir, { recursive: true });
  for (let index = 0; index < wave.pages.length; index += 1) {
    const spec = wave.specs[index];
    if (spec.role !== "dashboard" && wave.pages.length <= 3) continue;
    await wave.pages[index].evaluate(() => window.scrollTo(0, 0)).catch(() => undefined);
    await wave.pages[index]
      .screenshot({ path: path.join(screenshotDir, `${prefix}-${spec.tabId}.png`), fullPage: false })
      .catch(() => undefined);
  }
}

async function runOrdinaryScenario(browser: Browser, server: WorkbenchServer, profile: ProfileConfig, tier: number, repeatIndex: number): Promise<ScenarioResult> {
  const context = await browser.newContext({
    viewport: profile.viewport,
    deviceScaleFactor: profile.deviceScaleFactor,
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    colorScheme: profile.colorScheme,
    ignoreHTTPSErrors: true
  });
  const collector = new ContextNetworkCollector(context);
  const scenarioId = `${profile.id}-t${tier}-r${repeatIndex}`;
  const startedAt = Date.now();
  const wave = await runWave({ context, collector, server, profile, tier, repeatIndex, scenarioId, interact: true });
  await captureWaveScreenshots(wave, scenarioId);
  const result = buildScenarioResult(wave, profile, tier, repeatIndex, startedAt);
  await context.close();
  return result;
}

async function runMemoryProtocol(browser: Browser, browserPid: number | null, server: WorkbenchServer, profile: ProfileConfig, repeatIndex: number): Promise<{ scenario: ScenarioResult; memory: MemorySummary }> {
  const tier = config.concurrencyTiers[2] ?? 6;
  const context = await browser.newContext({
    viewport: profile.viewport,
    deviceScaleFactor: profile.deviceScaleFactor,
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    colorScheme: profile.colorScheme,
    ignoreHTTPSErrors: true
  });
  const collector = new ContextNetworkCollector(context);
  const sampler = new BrowserMemorySampler(() => browserPid);
  sampler.start(150);
  const rounds: MemoryRound[] = [];

  const firstScenarioId = `${profile.id}-t${tier}-r${repeatIndex}-memory-wave1`;
  sampler.beginRound(1);
  const startedAt = Date.now();
  const wave1 = await runWave({ context, collector, server, profile, tier, repeatIndex, scenarioId: firstScenarioId, interact: true });
  await captureWaveScreenshots(wave1, `${profile.id}-t${tier}-r${repeatIndex}-memory-wave1`);
  for (const page of wave1.pages) await page.close().catch(() => undefined);
  await sleep(1200);
  const firstRound = await sampler.endRound();
  if (firstRound) rounds.push(firstRound);

  for (let round = 2; round <= config.memoryRounds; round += 1) {
    sampler.beginRound(round);
    const scenarioId = `${profile.id}-t${tier}-r${repeatIndex}-memory-wave${round}`;
    const wave = await runWave({ context, collector, server, profile, tier, repeatIndex, scenarioId, interact: false });
    for (const page of wave.pages) await page.close().catch(() => undefined);
    await sleep(1000);
    const memoryRound = await sampler.endRound();
    if (memoryRound) rounds.push(memoryRound);
  }
  sampler.stop();
  allMemoryRounds.push(...rounds);
  const memory = summarizeMemory(rounds);
  const scenario = buildScenarioResult(wave1, profile, tier, repeatIndex, startedAt, memory);
  await context.close();
  return { scenario, memory };
}

async function main(): Promise<void> {
  await writeJson(path.join(acceptanceDir, "started.json"), { startedAt: new Date().toISOString(), args, quick, repeatCount, profiles: profiles.map((profile) => profile.id) });
  const server = await createWorkbenchServer({ shape: { bandwidthMbps: config.profiles[0].bandwidthMbps, rttMs: config.profiles[0].rttMs } });
  buildAttestation = await attestBuild(server);
  await writeJson(path.join(acceptanceDir, "build-attestation.json"), buildAttestation);
  if (!buildAttestation.passed) {
    await writeJson(path.join(acceptanceDir, "results.json"), { pass: false, stage: "build-attestation", buildAttestation });
    await server.close();
    throw new Error("构建产物标识与托管来源核对失败，禁止开始验收");
  }

  const browser = await launchBrowser();
  const browserCdp: CDPSession = await browser.newBrowserCDPSession();
  const processInfo = (await browserCdp.send("SystemInfo.getProcessInfo")) as {
    processInfo: Array<{ id: number; type: string; cpuTime: number }>;
  };
  const browserPid = processInfo.processInfo.find((process) => process.type === "browser")?.id ?? processInfo.processInfo[0]?.id ?? null;
  console.log(`BROWSER_PID ${browserPid} processCount=${processInfo.processInfo.length}`);
  const fontConfigPath = await prepareChromiumFontConfig();
  const browserInfo = {
    engine: "Chromium",
    version: browser.version(),
    headless: true,
    launchArgs: browserLaunchArgs,
    chromiumLibraryPath: findChromiumLibraryPath(),
    fontConfigPath,
    bundledChineseFont: path.join(projectRoot, "runtime", "fonts", "wqy-microhei.ttc"),
    cdpBrowserPid: browserPid,
    memoryMeasurement: "以 CDP SystemInfo 返回的 browser 进程为根，枚举 /proc 后代进程并合计 VmRSS/stat RSS；逐 150ms 采样取每轮峰值。",
    processModelNote: "同一来源工作台的六个同源标签使用 --process-per-site 共享渲染进程，作为值班工位托管浏览器配置的一部分记录。"
  };
  await writeJson(path.join(acceptanceDir, "browser.json"), browserInfo);
  const matrix: ScenarioResult[] = [];
  const repeatRuns: Array<{ repeatIndex: number; scenario: ScenarioResult; memory: MemorySummary }> = [];
  try {
    for (const profile of profiles) {
      server.setShape({ bandwidthMbps: profile.bandwidthMbps, rttMs: profile.rttMs });
      for (const tier of config.concurrencyTiers) {
        if (profile.id === config.profiles[0].id && tier === 6) {
          const primary = await runMemoryProtocol(browser, browserPid, server, profile, 0);
          matrix.push(primary.scenario);
          repeatRuns.push({ repeatIndex: 0, ...primary });
          for (let repeatIndex = 1; repeatIndex < repeatCount; repeatIndex += 1) {
            const repeat = await runMemoryProtocol(browser, browserPid, server, profile, repeatIndex);
            repeatRuns.push({ repeatIndex, ...repeat });
          }
        } else {
          matrix.push(await runOrdinaryScenario(browser, server, profile, tier, 0));
        }
      }
    }

    const repeatability = repeatRuns.map((run) => ({
      repeatIndex: run.repeatIndex,
      firstReadableMaxMs: run.scenario.firstReadableMaxMs,
      duplicateRequestRatio: run.scenario.duplicateRequestRatio,
      interactionP95Ms: run.scenario.interactionStats["core-interaction"].p95Ms,
      interactionMaxMs: run.scenario.interactionStats["core-interaction"].maxMs,
      memoryPeakMiB: run.memory.peakRssMiB,
      memoryConvergencePass: run.memory.convergencePass,
      scenarioPass: run.scenario.pass
    }));
    const spread = (values: number[]): number => (values.length ? Math.max(...values) - Math.min(...values) : 0);
    const repeatStability = {
      runs: repeatability,
      spreads: {
        firstReadableMaxMs: spread(repeatability.map((run) => run.firstReadableMaxMs)),
        duplicateRequestRatio: spread(repeatability.map((run) => run.duplicateRequestRatio)),
        interactionP95Ms: spread(repeatability.map((run) => run.interactionP95Ms)),
        interactionMaxMs: spread(repeatability.map((run) => run.interactionMaxMs)),
        memoryPeakMiB: spread(repeatability.map((run) => run.memoryPeakMiB))
      },
      tolerances: {
        firstReadableMaxMs: config.thresholds.repeatFirstReadableSpreadMs,
        interactionP95Ms: config.thresholds.repeatInteractionP95SpreadMs,
        memoryPeakMiB: config.thresholds.repeatMemoryPeakSpreadMiB
      },
      pass: false
    };
    repeatStability.pass =
      repeatStability.spreads.firstReadableMaxMs <= config.thresholds.repeatFirstReadableSpreadMs &&
      repeatStability.spreads.interactionP95Ms <= config.thresholds.repeatInteractionP95SpreadMs &&
      repeatStability.spreads.memoryPeakMiB <= config.thresholds.repeatMemoryPeakSpreadMiB &&
      repeatability.every((run) => run.scenarioPass && run.memoryConvergencePass);

    const matrixPass = matrix.every((scenario) => scenario.pass);
    const overallPass = Boolean(buildAttestation.passed && matrixPass && repeatStability.pass);
    const verdict = overallPass
      ? "FULL_ROLLOUT_ALL_STATION_TIERS"
      : matrix.some((scenario) => scenario.pass)
        ? "CONDITIONAL_ROLLOUT_BY_PROFILE"
        : "BLOCKED_NO_ROLLOUT";

    const results = {
      schema: "sorting-multitab-acceptance/v1",
      generatedAt: new Date().toISOString(),
      runCommand: "npm run audit",
      quick,
      config,
      browser: browserInfo,
      datasetSummary: dataset.counts,
      boundaries: dataset.boundaries,
      buildAttestation,
      matrix,
      repeatability: repeatStability,
      verdict,
      overallPass,
      conclusion: overallPass
        ? "真实 Chromium 同轮验证通过：1/3/6 标签页在三档网络、RTT、DPR 与视口组合下首屏、共享下载、交互、内存和复现性均满足界限，可全量推送全部工位。"
        : "存在未达标档位或复现波动，需按 artifacts/acceptance 中的标签与资源归属整改后再裁定。"
    };

    await writeJson(path.join(acceptanceDir, "results.json"), results);
    await writeJsonl(path.join(acceptanceDir, "tab-observations.jsonl"), allTabMetrics);
    await writeJsonl(path.join(acceptanceDir, "network-ledger.jsonl"), allNetworkRecords);
    await writeJsonl(path.join(acceptanceDir, "interactions.jsonl"), allSamples);
    await writeJsonl(path.join(acceptanceDir, "memory-rounds.jsonl"), allMemoryRounds);
    await writeJsonl(path.join(acceptanceDir, "server-access.jsonl"), server.logs as ServerLogEntry[]);
    await writeJson(path.join(acceptanceDir, "conflicts.json"), {
      generatedAt: new Date().toISOString(),
      conflicts: matrix.flatMap((scenario) => scenario.conflicts),
      detection: matrix.map((scenario) => ({ scenarioId: scenario.scenarioId, ...scenario.conflictDetection }))
    });
    console.log(JSON.stringify({ overallPass, verdict, matrixPass, repeatPass: repeatStability.pass, scenarios: matrix.map((scenario) => ({ id: scenario.scenarioId, pass: scenario.pass, failures: scenario.failures, firstMax: scenario.firstReadableMaxMs, dup: scenario.duplicateRequestRatio, p95: scenario.interactionStats["core-interaction"].p95Ms, max: scenario.interactionStats["core-interaction"].maxMs, memory: scenario.memory?.peakRssMiB })) }, null, 2));
  } finally {
    await browser.close().catch(() => undefined);
    await server.close().catch(() => undefined);
  }
}

main().catch((error: unknown) => {
  console.error(error);
  process.exitCode = 1;
});
