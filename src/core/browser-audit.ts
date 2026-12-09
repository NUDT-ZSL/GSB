import { pathToFileURL } from "node:url";
import { existsSync } from "node:fs";
import { resolve } from "node:path";
import type { Browser, BrowserContext, Page } from "playwright";
import { MATRIX_PROFILES, expandQuantity, type MapFragment, type MatrixProfile } from "./corpus.js";
import { ProcessTreeMemorySampler } from "./browser.js";
import { ROOT } from "../util.js";

export interface RequestRecord {
  roundId: string;
  url: string;
  method: string;
  resourceType: string;
  failed?: boolean;
  failureText?: string;
}

export interface ScriptRecord {
  roundId: string;
  url: string;
  scriptId: string;
}

export interface DomScriptRecord {
  src: string;
  type: string;
  textLength: number;
}

export interface FieldCheckRecord {
  roundId: string;
  fragmentId: string;
  sourceBatchId: string;
  expectedDecision: string;
  actualDecision: string;
  placeMatch: boolean;
  sheetMatch: boolean;
  hrefMatch: boolean | null;
  linkTextMatch: boolean | null;
  richContentMatch: boolean;
  replacementMatch: boolean | null;
  fragmentOk: boolean;
  observedPlace: string;
  observedSheet: string;
  observedHref: string | null;
}

export interface ClickRecord {
  roundId: string;
  sourceBatchId: string;
  fragmentId: string;
  expectedPath: string;
  expectedSheetNo: string;
  clickedHref: string;
  landedUrl: string;
  landedProtocol: string | null;
  landedHost: string | null;
  landedPath: string | null;
  landingSheetMatch: boolean;
  landingPlaceMatch: boolean;
  catalogRequestCount: number;
  ok: boolean;
  error?: string;
  durationMs: number;
}

export interface RoundResult {
  roundId: string;
  profileId: string;
  label: string;
  viewportLabel: string;
  bandwidthLabel: string;
  quantityTier: string;
  quantityMultiplier: number;
  url: string;
  startedAt: string;
  durationMs: number;
  expectedFragmentCount: number;
  renderedFragmentCount: number;
  fieldChecks: {
    total: number;
    passed: number;
    rate: number;
    fragmentOkCount: number;
    fragmentConsistencyRate: number;
    legalTotal: number;
    legalCorrect: number;
    legalRetentionRate: number;
    mismatches: FieldCheckRecord[];
  };
  clicks: {
    total: number;
    ok: number;
    failed: number;
  };
  requests: {
    total: number;
    externalHostCount: number;
    catalogCount: number;
    failedCount: number;
    externalUrls: string[];
  };
  catalogRequestsByBatch: Record<string, number>;
  declaredLinksByBatch: Record<string, number>;
  batchQuotaViolations: Array<{ batchId: string; catalogRequests: number; declaredLinks: number }>;
  scripts: {
    parsedCount: number;
    fragmentTriggeredCount: number;
    urls: string[];
    domScripts: DomScriptRecord[];
  };
  consoleErrors: string[];
  pageErrors: string[];
  canaries: Record<string, unknown>;
  memory: {
    peakRssMb: number;
    finalRssMb: number;
    sampleCount: number;
  };
  screenshotPath: string;
  pass: boolean;
  failures: string[];
}

export interface OfflineCheckResult {
  path: string;
  exists: boolean;
  fragmentCount: number;
  anchorCount: number;
  firstHref: string | null;
  clickedLandedUrl: string | null;
  externalRequestCount: number;
  canaries: Record<string, unknown>;
  pass: boolean;
  failures: string[];
}

interface Collectors {
  requests: RequestRecord[];
  scripts: ScriptRecord[];
  consoleErrors: string[];
  pageErrors: string[];
  navigations: string[];
}

function normalizeText(value: string): string {
  return value.replace(/\s+/g, " ").trim();
}

function isLocalHttpUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return (
      (parsed.protocol === "http:" || parsed.protocol === "https:") &&
      ["127.0.0.1", "localhost", "::1"].includes(parsed.hostname)
    );
  } catch {
    return false;
  }
}

function attachCollectors(context: BrowserContext, page: Page, roundId: string): Collectors {
  const collectors: Collectors = {
    requests: [],
    scripts: [],
    consoleErrors: [],
    pageErrors: [],
    navigations: [],
  };
  context.on("request", (request) => {
    collectors.requests.push({
      roundId,
      url: request.url(),
      method: request.method(),
      resourceType: request.resourceType(),
    });
  });
  context.on("requestfailed", (request) => {
    collectors.requests.push({
      roundId,
      url: request.url(),
      method: request.method(),
      resourceType: request.resourceType(),
      failed: true,
      failureText: request.failure()?.errorText ?? "request failed",
    });
  });
  page.on("console", (message) => {
    if (message.type() === "error") {
      collectors.consoleErrors.push(message.text());
    }
  });
  page.on("pageerror", (error) => {
    collectors.pageErrors.push(error.message);
  });
  page.on("framenavigated", (frame) => {
    if (frame === page.mainFrame()) {
      collectors.navigations.push(frame.url());
    }
  });
  return collectors;
}

async function emulateBandwidth(page: Page, profile: MatrixProfile): Promise<void> {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Network.enable");
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: profile.bandwidth.latencyMs,
    downloadThroughput: profile.bandwidth.downloadThroughputBps,
    uploadThroughput: profile.bandwidth.uploadThroughputBps,
  });
}

async function attachScriptCollector(page: Page, roundId: string, collectors: Collectors): Promise<void> {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Debugger.enable");
  cdp.on("Debugger.scriptParsed", (payload: { url?: string; scriptId?: string }) => {
    collectors.scripts.push({
      roundId,
      url: payload.url ?? "",
      scriptId: payload.scriptId ?? "",
    });
  });
}

function compareDomRows(
  domRows: Array<Record<string, string | null>>,
  selected: MapFragment[],
  roundId: string,
): FieldCheckRecord[] {
  const expectedById = new Map(selected.map((fragment) => [fragment.id, fragment]));
  return domRows.map((row) => {
    const fragmentId = String(row.id ?? "");
    const expected = expectedById.get(fragmentId);
    const actualDecision = String(row.decision ?? "");
    const placeMatch = Boolean(expected) && row.place === expected?.placeName;
    const sheetMatch = Boolean(expected) && row.sheet === expected?.sheetNo;
    let hrefMatch: boolean | null = null;
    let linkTextMatch: boolean | null = null;
    let richContentMatch = false;
    let replacementMatch: boolean | null = null;

    if (expected) {
      const richText = normalizeText(String(row.richText ?? ""));
      richContentMatch =
        richText.includes(normalizeText(expected.placeName)) &&
        richText.includes(normalizeText(expected.annotation));
      if (expected.expectation.decision === "release") {
        hrefMatch = row.hrefAttr === expected.expectation.expectedHref;
        linkTextMatch = normalizeText(String(row.linkText ?? "")) === normalizeText(expected.linkText);
        replacementMatch = false;
      } else {
        hrefMatch = row.hrefAttr === null;
        linkTextMatch = null;
        replacementMatch =
          Boolean(row.replacement) &&
          String(row.replacement).includes(expected.sheetNo) &&
          !row.hrefAttr;
      }
    }

    const fragmentOk =
      Boolean(expected) &&
      placeMatch &&
      sheetMatch &&
      richContentMatch &&
      (expected?.expectation.decision === "release"
        ? hrefMatch === true && linkTextMatch === true
        : replacementMatch === true) &&
      actualDecision === expected?.expectation.decision;

    return {
      roundId,
      fragmentId,
      sourceBatchId: String(row.batchId ?? expected?.batchId ?? ""),
      expectedDecision: expected?.expectation.decision ?? "missing",
      actualDecision,
      placeMatch,
      sheetMatch,
      hrefMatch,
      linkTextMatch,
      richContentMatch,
      replacementMatch,
      fragmentOk,
      observedPlace: String(row.place ?? ""),
      observedSheet: String(row.sheet ?? ""),
      observedHref: row.hrefAttr ?? null,
    };
  });
}

async function clickReleaseLinks(
  page: Page,
  fragments: MapFragment[],
  collectors: Collectors,
  roundId: string,
): Promise<ClickRecord[]> {
  const clicks: ClickRecord[] = [];
  const context = page.context();
  const releaseFragments = fragments.filter((fragment) => fragment.expectation.decision === "release");
  for (const fragment of releaseFragments) {
    const linkSelector = `article[data-fragment-id="${fragment.id}"] a.map-link`;
    const locator = page.locator(linkSelector).first();
    const beforeRequestCount = collectors.requests.length;
    const started = performance.now();
    const record: ClickRecord = {
      roundId,
      sourceBatchId: fragment.batchId,
      fragmentId: fragment.id,
      expectedPath: fragment.declaredPath,
      expectedSheetNo: fragment.sheetNo,
      clickedHref: fragment.expectation.expectedHref,
      landedUrl: "",
      landedProtocol: null,
      landedHost: null,
      landedPath: null,
      landingSheetMatch: false,
      landingPlaceMatch: false,
      catalogRequestCount: 0,
      ok: false,
      durationMs: 0,
    };
    let popup: Page | null = null;
    try {
      const popupReady = context.waitForEvent("page", { timeout: 10_000 });
      await locator.click({ timeout: 10_000 });
      popup = await popupReady;
      await popup.waitForURL((url) => url.pathname === fragment.declaredPath, { timeout: 15_000 });
      record.landedUrl = popup.url();
      const landed = new URL(record.landedUrl);
      record.landedProtocol = landed.protocol;
      record.landedHost = landed.hostname;
      record.landedPath = landed.pathname;
      const landingSheet = await popup.locator('[data-field="landing-sheet-no"]').textContent({ timeout: 5_000 });
      const landingPlace = await popup.locator('[data-field="landing-place"]').textContent({ timeout: 5_000 });
      record.landingSheetMatch = normalizeText(landingSheet ?? "") === fragment.sheetNo;
      record.landingPlaceMatch = normalizeText(landingPlace ?? "") === fragment.placeName;
      record.catalogRequestCount = collectors.requests
        .slice(beforeRequestCount)
        .filter((request) => {
          try {
            return new URL(request.url).pathname === fragment.declaredPath;
          } catch {
            return false;
          }
        }).length;
      record.ok =
        landed.pathname === fragment.declaredPath &&
        record.landingSheetMatch &&
        record.landingPlaceMatch &&
        record.catalogRequestCount >= 1;
    } catch (error) {
      record.error = error instanceof Error ? error.message : String(error);
    } finally {
      if (popup) {
        await popup.close().catch(() => undefined);
      }
    }
    record.durationMs = Number((performance.now() - started).toFixed(2));
    clicks.push(record);
    if (process.env.AUDIT_VERBOSE === "1") {
      console.log(
        `[click] ${roundId} ${fragment.id} ok=${record.ok} ${record.durationMs}ms path=${record.landedPath ?? "-"} requests=${record.catalogRequestCount}${record.error ? ` error=${record.error}` : ""}`,
      );
    }
  }
  return clicks;
}

export interface AuditRoundOptions {
  baseUrl: string;
  browser: Browser;
  profile: MatrixProfile;
  screenshotDir: string;
  batchId?: string;
  rootPid?: number;
}

export async function auditRound(options: AuditRoundOptions): Promise<{
  result: RoundResult;
  fieldChecks: FieldCheckRecord[];
  clicks: ClickRecord[];
  requests: RequestRecord[];
}> {
  const { baseUrl, browser, profile, screenshotDir, batchId, rootPid } = options;
  const roundId = profile.id;
  const fragments = getAuditCorpus();
  const selectedFragments = expandQuantity(fragments, profile.quantityTier.id);

  const context = await browser.newContext({
    viewport: { width: profile.viewport.width, height: profile.viewport.height },
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    serviceWorkers: "block",
  });
  const page = await context.newPage();
  const collectors = attachCollectors(context, page, roundId);
  await emulateBandwidth(page, profile);
  await attachScriptCollector(page, roundId, collectors);
  context.on("page", (popup) => {
    void emulateBandwidth(popup, profile).catch(() => undefined);
  });

  const memory = new ProcessTreeMemorySampler(rootPid);
  memory.start(500);
  const startedAt = new Date().toISOString();
  const started = performance.now();
  const url = `${baseUrl}/?round=${encodeURIComponent(roundId)}&scale=${profile.quantityTier.id}&viewport=${encodeURIComponent(profile.viewport.label)}&bandwidth=${profile.bandwidth.id}${batchId ? `&batch=${encodeURIComponent(batchId)}` : ""}`;
  const failures: string[] = [];

  try {
    await page.goto(url, { waitUntil: "networkidle", timeout: 30_000 });
    await page.waitForFunction(
      (expectedCount) =>
        window.__MAP_TOPIC_AUDIT__?.ready === true &&
        document.querySelectorAll(".map-fragment").length === expectedCount,
      selectedFragments.length,
      { timeout: 20_000 },
    );
  } catch (error) {
    failures.push(`页面加载或渲染等待失败：${error instanceof Error ? error.message : String(error)}`);
  }

  await page.screenshot({ path: resolve(screenshotDir, `${roundId}.png`), fullPage: false }).catch((error) => {
    failures.push(`截图失败：${error.message}`);
  });

  const domRows = await page
    .$$eval(".map-fragment", (elements) =>
      elements.map((element) => {
        const anchor = element.querySelector("a.map-link") as HTMLAnchorElement | null;
        const replacement = element.querySelector(".link-quarantine");
        return {
          id: element.getAttribute("data-fragment-id"),
          batchId: element.getAttribute("data-source-batch"),
          decision: element.getAttribute("data-decision"),
          scope: element.getAttribute("data-scope"),
          place: element.querySelector('[data-field="place-name"]')?.textContent ?? "",
          sheet: element.querySelector('[data-field="sheet-no"]')?.textContent ?? "",
          hrefAttr: anchor?.getAttribute("href") ?? null,
          hrefResolved: anchor?.href ?? null,
          linkText: anchor?.textContent ?? "",
          richText: element.querySelector('[data-field="rich-text"]')?.textContent ?? "",
          replacement: replacement?.textContent ?? null,
        };
      }),
    )
    .catch(() => []);

  const fieldChecks = compareDomRows(domRows, selectedFragments, roundId);
  const clicks = failures.length === 0 ? await clickReleaseLinks(page, selectedFragments, collectors, roundId) : [];

  const domScripts: DomScriptRecord[] = await page
    .evaluate(() =>
      Array.from(document.querySelectorAll("script")).map((script) => ({
        src: script.src,
        type: script.type,
        textLength: script.textContent?.length ?? 0,
      })),
    )
    .catch(() => []);
  const canaries = await page.evaluate(() => ({
    fragmentScript: window.__GSB_FRAGMENT_SCRIPT_CANARY__ ?? null,
    imageError: window.__GSB_IMG_CANARY__ ?? null,
    svgLoad: window.__GSB_SVG_CANARY__ ?? null,
    clickHandler: window.__GSB_CLICK_CANARY__ ?? null,
  })).catch(() => ({ evaluateError: "canary evaluation failed" }));

  const memoryMetrics = await memory.stop();
  const durationMs = Number((performance.now() - started).toFixed(2));
  await context.close().catch(() => undefined);

  const externalRequests = collectors.requests.filter((request) => {
    try {
      const parsed = new URL(request.url);
      return (parsed.protocol === "http:" || parsed.protocol === "https:") && !isLocalHttpUrl(request.url);
    } catch {
      return false;
    }
  });
  const catalogRequests = collectors.requests.filter((request) => {
    try {
      return new URL(request.url).pathname.startsWith("/catalog/sheets/");
    } catch {
      return false;
    }
  });

  const catalogRequestsByBatch: Record<string, number> = {};
  const declaredLinksByBatch: Record<string, number> = {};
  const pathToBatch = new Map(selectedFragments.map((fragment) => [fragment.declaredPath, fragment.batchId]));
  for (const fragment of selectedFragments) {
    declaredLinksByBatch[fragment.batchId] = (declaredLinksByBatch[fragment.batchId] ?? 0) + 1;
  }
  for (const request of catalogRequests) {
    try {
      const pathname = new URL(request.url).pathname;
      const batchId = pathToBatch.get(pathname) ?? "unknown";
      catalogRequestsByBatch[batchId] = (catalogRequestsByBatch[batchId] ?? 0) + 1;
    } catch {
      // ignore malformed URL
    }
  }
  const batchQuotaViolations = Object.entries(declaredLinksByBatch)
    .map(([batchId, declaredLinks]) => ({
      batchId,
      catalogRequests: catalogRequestsByBatch[batchId] ?? 0,
      declaredLinks,
    }))
    .filter((item) => item.catalogRequests > item.declaredLinks);

  const fieldPassed = fieldChecks.filter((check) => check.fragmentOk).length;
  const legalChecks = fieldChecks.filter((check) => check.expectedDecision === "release");
  const legalCorrect = legalChecks.filter((check) => check.fragmentOk).length;
  const clickOk = clicks.filter((click) => click.ok).length;
  const domFragmentScripts = domScripts.filter(
    (script) => !script.src.includes("/assets/index-") && script.textLength > 0,
  );
  const topicOrigin = new URL(url).origin;
  const cdpDocumentScripts = collectors.scripts.filter((script) => {
    try {
      const parsed = new URL(script.url);
      return parsed.origin === topicOrigin && !parsed.pathname.startsWith("/assets/");
    } catch {
      return false;
    }
  });
  const fragmentTriggeredCount = domFragmentScripts.length + cdpDocumentScripts.length;

  if (domRows.length !== selectedFragments.length) {
    failures.push(`DOM 片段数 ${domRows.length} != 期望 ${selectedFragments.length}`);
  }
  if (fieldPassed !== fieldChecks.length) {
    failures.push(`逐字段一致性失败 ${fieldChecks.length - fieldPassed}/${fieldChecks.length}`);
  }
  if (clicks.length !== legalChecks.length || clickOk !== clicks.length) {
    failures.push(`链接点击核验失败 ${clickOk}/${clicks.length}（合法链接 ${legalChecks.length}）`);
  }
  if (externalRequests.length > 0) {
    failures.push(`授权范围外主机请求 ${externalRequests.length}`);
  }
  if (batchQuotaViolations.length > 0) {
    failures.push(`批次站内核验请求超过声明链接数：${JSON.stringify(batchQuotaViolations)}`);
  }
  if (fragmentTriggeredCount > 0) {
    failures.push(
      `发现片段触发脚本事件 ${fragmentTriggeredCount}：${JSON.stringify({
        cdpDocumentScripts,
        domFragmentScripts,
      })}`,
    );
  }
  if (collectors.pageErrors.length > 0) {
    failures.push(`页面错误 ${collectors.pageErrors.length}: ${collectors.pageErrors.slice(0, 3).join(" | ")}`);
  }
  const canaryValues = Object.values(canaries).filter((value) => value !== null && value !== undefined);
  if (canaryValues.length > 0) {
    failures.push(`片段脚本金丝雀被执行：${JSON.stringify(canaries)}`);
  }

  const result: RoundResult = {
    roundId,
    profileId: profile.id,
    label: `${profile.viewport.label} / ${profile.bandwidth.label} / ${profile.quantityTier.label}`,
    viewportLabel: profile.viewport.label,
    bandwidthLabel: profile.bandwidth.label,
    quantityTier: profile.quantityTier.id,
    quantityMultiplier: profile.quantityTier.multiplier,
    url,
    startedAt,
    durationMs,
    expectedFragmentCount: selectedFragments.length,
    renderedFragmentCount: domRows.length,
    fieldChecks: {
      total: fieldChecks.length,
      passed: fieldPassed,
      rate: Number((fieldPassed / Math.max(1, fieldChecks.length)).toFixed(6)),
      fragmentOkCount: fieldPassed,
      fragmentConsistencyRate: Number((fieldPassed / Math.max(1, fieldChecks.length)).toFixed(6)),
      legalTotal: legalChecks.length,
      legalCorrect,
      legalRetentionRate: Number((legalCorrect / Math.max(1, legalChecks.length)).toFixed(6)),
      mismatches: fieldChecks.filter((check) => !check.fragmentOk),
    },
    clicks: { total: clicks.length, ok: clickOk, failed: clicks.length - clickOk },
    requests: {
      total: collectors.requests.length,
      externalHostCount: externalRequests.length,
      catalogCount: catalogRequests.length,
      failedCount: collectors.requests.filter((request) => request.failed).length,
      externalUrls: externalRequests.map((request) => request.url),
    },
    catalogRequestsByBatch,
    declaredLinksByBatch,
    batchQuotaViolations,
    scripts: {
      parsedCount: collectors.scripts.length,
      fragmentTriggeredCount,
      urls: collectors.scripts.map((script) => script.url),
      domScripts,
    },
    consoleErrors: collectors.consoleErrors,
    pageErrors: collectors.pageErrors,
    canaries: canaries as Record<string, unknown>,
    memory: memoryMetrics,
    screenshotPath: resolve(screenshotDir, `${roundId}.png`),
    pass: failures.length === 0,
    failures,
  };

  return { result, fieldChecks, clicks, requests: collectors.requests };
}

let auditCorpusCache: MapFragment[] | null = null;
export function setAuditCorpus(fragments: MapFragment[]): void {
  auditCorpusCache = fragments;
}
function getAuditCorpus(): MapFragment[] {
  if (!auditCorpusCache) {
    throw new Error("audit corpus was not initialized");
  }
  return auditCorpusCache;
}

export async function auditOfflinePackage(browser: Browser): Promise<OfflineCheckResult> {
  const packageIndex = resolve(ROOT, "dist/offline-package/map-topic-offline/index.html");
  const result: OfflineCheckResult = {
    path: packageIndex,
    exists: existsSync(packageIndex),
    fragmentCount: 0,
    anchorCount: 0,
    firstHref: null,
    clickedLandedUrl: null,
    externalRequestCount: 0,
    canaries: {},
    pass: false,
    failures: [],
  };
  if (!result.exists) {
    result.failures.push("offline package index.html missing");
    return result;
  }
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, locale: "zh-CN" });
  const page = await context.newPage();
  const requests: RequestRecord[] = [];
  context.on("request", (request) => {
    requests.push({ roundId: "offline-package", url: request.url(), method: request.method(), resourceType: request.resourceType() });
  });
  try {
    await page.goto(pathToFileURL(packageIndex).href, { waitUntil: "load", timeout: 15_000 });
    await page.waitForSelector(".map-fragment", { timeout: 10_000 });
    result.fragmentCount = await page.locator(".map-fragment").count();
    result.anchorCount = await page.locator("a.map-link").count();
    result.firstHref = await page.locator("a.map-link").first().getAttribute("href");
    result.canaries = await page.evaluate(() => ({
      script: window.__GSB_FRAGMENT_SCRIPT_CANARY__ ?? null,
      img: window.__GSB_IMG_CANARY__ ?? null,
    }));
    await Promise.all([
      page.waitForURL(
      (url) => url.pathname.endsWith("/catalog/sheets/GSB-NW-001.html"),
        { timeout: 10_000 },
      ),
      page.locator("a.map-link").first().click({ timeout: 10_000 }),
    ]);
    result.clickedLandedUrl = page.url();
  } catch (error) {
    result.failures.push(error instanceof Error ? error.message : String(error));
  }
  result.externalRequestCount = requests.filter((request) => {
    try {
      const parsed = new URL(request.url);
      return parsed.protocol.startsWith("http") && !isLocalHttpUrl(request.url);
    } catch {
      return false;
    }
  }).length;
  if (result.fragmentCount !== 100) {
    result.failures.push(`offline fragment count ${result.fragmentCount} != 100`);
  }
  if (result.anchorCount !== 80) {
    result.failures.push(`offline safe anchor count ${result.anchorCount} != 80`);
  }
  if (!result.firstHref?.startsWith("catalog/sheets/")) {
    result.failures.push(`offline first relative href unexpected: ${result.firstHref}`);
  }
  if (!result.clickedLandedUrl?.includes("/catalog/sheets/GSB-NW-001.html")) {
    result.failures.push(`offline click landing mismatch: ${result.clickedLandedUrl}`);
  }
  if (result.externalRequestCount > 0) {
    result.failures.push(`offline external requests ${result.externalRequestCount}`);
  }
  result.pass = result.failures.length === 0;
  await context.close().catch(() => undefined);
  return result;
}
