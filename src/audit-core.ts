import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import type {
  Browser,
  BrowserContext,
  Page,
  Request,
} from "playwright";
import {
  compareRasters,
  contentBBox,
  cropRaster,
  decodePng,
  rectMaxDelta,
  type Raster,
} from "./image.js";
import type {
  BrowserPageAudit,
  CorpusManifest,
  FragmentDecision,
  FragmentManifestEntry,
  ModeObservation,
  RejectionLocator,
  SessionAudit,
  UseMode,
} from "./types.js";
import { sanitizeSvg } from "./svg.js";
import {
  createRunId,
  isExternalUrl,
  listFilesRecursive,
  nowIso,
  ratio,
  round,
  sha256,
} from "./util.js";

export const OUTLINE_MIN = 0.96;
export const LEGEND_MIN = 0.98;
export const GEOMETRY_MAX_PX = 1;

interface AuditOptions {
  manifest: CorpusManifest;
  fixtureRoot: string;
  distDir: string;
  baseUrl: string;
  browser: Browser;
  concurrency: number;
  runKind: "ordered" | "shuffled" | "repeat" | "scale3" | "recheck";
  probeRaw: boolean;
  skipPageAudit?: boolean;
  executablePath?: string;
  librariesPath?: string;
}

export interface AuditResult {
  runId: string;
  decisions: FragmentDecision[];
  session: SessionAudit;
  outOfBounds: Array<{
    fragmentId: string;
    mode: UseMode;
    source: string;
    category: RejectionLocator["category"];
  }>;
  elapsedMs: number;
  phaseMs: {
    setupMs: number;
    pageAuditMs: number;
    fragmentMeasureMs: number;
    rawProbeMs: number;
  };
}

export interface ComplianceAuditResult {
  pages: BrowserPageAudit[];
  totals: SessionAudit["totals"];
  externalUrls: string[];
  elapsedMs: number;
}

export async function auditPageCompliance(options: {
  browser: Browser;
  baseUrl: string;
  distDir: string;
  concurrency: number;
  scope?: "all" | "public";
}): Promise<ComplianceAuditResult> {
  const started = Date.now();
  const runId = createRunId();
  const context = await options.browser.newContext({
    viewport: { width: 1280, height: 900 },
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    serviceWorkers: "block",
    bypassCSP: false,
  });
  const externalRequestLog: string[] = [];
  await context.route("**/*", async (route) => {
    const url = route.request().url();
    if (isExternalUrl(url, options.baseUrl)) {
      externalRequestLog.push(url);
      await route.abort("blockedbyclient");
      return;
    }
    await route.continue();
  });
  const htmlFiles = (await listFilesRecursive(options.distDir))
    .filter(
      (file) =>
        file.endsWith(".html") && !file.endsWith("-audit.html"),
    )
    .map((file) => file.replace(`${options.distDir}/`, ""))
    .filter((file) =>
      options.scope === "public"
        ? file.startsWith("pages/") || file === "index.html" || file === "adjudication.html"
        : true,
    );
  const pages = await auditPageList(
    context,
    options.baseUrl,
    htmlFiles,
    options.concurrency,
    runId,
  );
  const totals = {
    pages: pages.length,
    requests: pages.reduce((sum, page) => sum + page.requests, 0),
    externalRequests: pages.reduce(
      (sum, page) => sum + page.externalRequests,
      0,
    ),
    scriptRequests: pages.reduce(
      (sum, page) => sum + page.scriptRequests,
      0,
    ),
    scriptParsedEvents: pages.reduce(
      (sum, page) => sum + page.scriptParsedEvents,
      0,
    ),
    scriptElements: pages.reduce(
      (sum, page) => sum + page.scriptElements,
      0,
    ),
    inlineEventHandlers: pages.reduce(
      (sum, page) => sum + page.inlineEventHandlers,
      0,
    ),
    pageErrors: pages.reduce((sum, page) => sum + page.pageErrors, 0),
  };
  await context.close();
  return {
    pages,
    totals,
    externalUrls: [...new Set(externalRequestLog)],
    elapsedMs: Date.now() - started,
  };
}

interface PageStats {
  requests: number;
  externalRequests: number;
  externalUrls: string[];
  scriptRequests: number;
  scriptParsedEvents: number;
  pageErrors: number;
  scriptElements: number;
  inlineEventHandlers: number;
  status: number;
  loadMs: number;
}

function pageKind(path: string): BrowserPageAudit["mode"] {
  if (path === "index.html" || path === "adjudication.html") {
    return "dashboard";
  }
  if (path.startsWith("pages/")) {
    return "public";
  }
  if (path.startsWith("preview/")) {
    return "preview";
  }
  return "editor";
}

function sourcePolicyCheck(
  uri: string,
  manifest: CorpusManifest,
): { ok: boolean; detail: string } {
  if (uri.includes("..")) {
    return { ok: false, detail: "path traversal is outside the authorized source" };
  }
  if (uri.startsWith(manifest.sourcePolicy.pathPrefix)) {
    return { ok: true, detail: "relative path under authorized same-origin prefix" };
  }
  try {
    const parsed = new URL(uri, "http://127.0.0.1");
    if (
      (parsed.protocol === "http:" || parsed.protocol === "https:") &&
      `${parsed.origin}${parsed.pathname}`.startsWith(
        `${manifest.sourcePolicy.origin}${manifest.sourcePolicy.pathPrefix}`,
      )
    ) {
      return { ok: true, detail: "absolute same-origin URL under authorized prefix" };
    }
  } catch {
    // Treat malformed declarations as unauthorized below.
  }
  return {
    ok: false,
    detail: `declared source is outside ${manifest.sourcePolicy.origin}${manifest.sourcePolicy.pathPrefix}`,
  };
}

function findExternalReferences(raw: string): string[] {
  const candidates: string[] = [];
  for (const match of raw.matchAll(
    /(?:href|src|xlink:href)\s*=\s*["']([^"']+)["']/gi,
  )) {
    const value = match[1]?.trim() ?? "";
    if (
      /^(?:https?:|\/\/|javascript:)/i.test(value) &&
      !value.startsWith("http://www.w3.org/")
    ) {
      candidates.push(value);
    }
  }
  for (const match of raw.matchAll(
    /url\(\s*["']?((?:https?:|\/\/)[^)"']+)/gi,
  )) {
    candidates.push(match[1] ?? "");
  }
  for (const match of raw.matchAll(
    /@import\s+url\(\s*["']?((?:https?:|\/\/)[^)"']+)/gi,
  )) {
    candidates.push(match[1] ?? "");
  }
  return [...new Set(candidates.filter(Boolean))];
}

function hasActiveContent(raw: string): boolean {
  return (
    /<script\b/i.test(raw) ||
    /<foreignObject\b/i.test(raw) ||
    /\son[a-z]+\s*=/i.test(raw) ||
    /javascript:/i.test(raw)
  );
}

function worstModeMode(
  modes: ModeObservation[],
): ModeObservation | undefined {
  return [...modes].sort((left, right) => {
    const leftPenalty =
      (1 - left.outlineConsistency) * 1.5 +
      (1 - left.legendConsistency) * 2 +
      (left.geometryDeltaFromReference ?? 99);
    const rightPenalty =
      (1 - right.outlineConsistency) * 1.5 +
      (1 - right.legendConsistency) * 2 +
      (right.geometryDeltaFromReference ?? 99);
    return rightPenalty - leftPenalty;
  })[0];
}

function sourceLocatorForMode(
  fragment: FragmentManifestEntry,
  mode: UseMode,
  assetPath: string,
): string {
  if (mode === "external") {
    return assetPath;
  }
  if (mode === "fragment") {
    return fragment.fragmentRef;
  }
  return "svg#fragment-inline";
}

interface PageCounter {
  begin: () => void;
  snapshot: () => PageStats;
}

function emptyStats(): PageStats {
  return {
    requests: 0,
    externalRequests: 0,
    externalUrls: [],
    scriptRequests: 0,
    scriptParsedEvents: 0,
    pageErrors: 0,
    scriptElements: 0,
    inlineEventHandlers: 0,
    status: 0,
    loadMs: 0,
  };
}

function createPageCounter(page: Page, baseUrl: string): PageCounter {
  let stats = emptyStats();
  page.on("request", (request: Request) => {
    stats.requests += 1;
    if (isExternalUrl(request.url(), baseUrl)) {
      stats.externalRequests += 1;
      stats.externalUrls.push(request.url());
    }
    if (request.resourceType() === "script") {
      stats.scriptRequests += 1;
    }
  });
  page.on("pageerror", () => {
    stats.pageErrors += 1;
  });
  return {
    begin: () => {
      stats = emptyStats();
    },
    snapshot: () => ({ ...stats, externalUrls: [...stats.externalUrls] }),
  };
}

async function ensureRendered(page: Page): Promise<void> {
  await page.evaluate(async () => {
    await document.fonts.ready;
    const images = Array.from(document.images);
    await Promise.all(
      images.map((image) =>
        image.complete ? Promise.resolve() : image.decode().catch(() => undefined),
      ),
    );
  });
  await page.waitForTimeout(40);
}

function measureMode(
  actual: Raster,
  reference: Raster,
  mode: UseMode,
  fragment: FragmentManifestEntry,
  assetPath: string,
  referenceBBox: ReturnType<typeof contentBBox>,
): ModeObservation {
  const metrics = compareRasters(
    actual,
    reference,
    fragment.expected.legend.region,
  );
  const rendered = metrics.contentBBox !== null;
  const geometryDeltaFromReference =
    metrics.contentBBox === null
      ? null
      : round(
          rectMaxDelta(metrics.contentBBox, referenceBBox),
          4,
        );
  const outline = metrics.outlineConsistency;
  const legend = metrics.legendConsistency;
  const offSpec =
    !rendered ||
    outline < OUTLINE_MIN ||
    legend < LEGEND_MIN ||
    geometryDeltaFromReference === null ||
    geometryDeltaFromReference > GEOMETRY_MAX_PX;
  return {
    mode,
    pagePath: `/preview/${fragment.id}.html`,
    sourceLocator: sourceLocatorForMode(fragment, mode, assetPath),
    sourceKind:
      mode === "external"
        ? "same-origin"
        : mode === "fragment"
          ? "fragment-reference"
          : "inline",
    rendered,
    outlineConsistency: outline,
    legendConsistency: legend,
    contentBBox: metrics.contentBBox,
    geometryDeltaFromReference,
    screenshotSha256: metrics.screenshotSha256,
    externalRequests: 0,
    scriptEvents: 0,
    verdict: offSpec ? "deviation" : "ok",
  };
}

async function openPage(
  page: Page,
  counter: PageCounter,
  baseUrl: string,
  path: string,
  runId: string,
): Promise<PageStats> {
  counter.begin();
  const response = await page.goto(
    `${baseUrl}/${path}?audit=${encodeURIComponent(runId)}`,
    { waitUntil: "domcontentloaded", timeout: 20_000 },
  );
  const stats = counter.snapshot();
  stats.status = response?.status() ?? 0;
  await page.waitForTimeout(20);
  const surface = await page.evaluate(() => {
    const scripts = document.querySelectorAll("script").length;
    let handlers = 0;
    for (const element of Array.from(document.querySelectorAll("*"))) {
      for (const attribute of Array.from(element.attributes)) {
        if (/^on[a-z]+$/i.test(attribute.name)) {
          handlers += 1;
        }
      }
    }
    return { scripts, handlers };
  });
  stats.scriptElements = surface.scripts;
  stats.inlineEventHandlers = surface.handlers;
  stats.scriptParsedEvents = Math.max(
    stats.scriptParsedEvents,
    surface.scripts,
  );
  stats.loadMs = await page.evaluate(() => {
    const navigation = performance.getEntriesByType(
      "navigation",
    )[0] as PerformanceNavigationTiming | undefined;
    return navigation
      ? Math.round(navigation.loadEventEnd - navigation.startTime)
      : Math.round(performance.now());
  });
  return stats;
}

async function auditPageList(
  context: BrowserContext,
  baseUrl: string,
  paths: string[],
  concurrency: number,
  runId: string,
): Promise<BrowserPageAudit[]> {
  const workers: Page[] = [];
  const workerCounters = new Map<Page, PageCounter>();
  for (let index = 0; index < Math.max(1, concurrency); index += 1) {
    const page = await context.newPage();
    workers.push(page);
    workerCounters.set(page, createPageCounter(page, baseUrl));
  }
  const results: BrowserPageAudit[] = [];
  let cursor = 0;
  async function worker(page: Page): Promise<void> {
    while (true) {
      const index = cursor;
      cursor += 1;
      if (index >= paths.length) {
        return;
      }
      const path = paths[index]!;
      const stats = await openPage(
        page,
        workerCounters.get(page)!,
        baseUrl,
        path,
        runId,
      );
      results.push({
        pagePath: `/${path}`,
        mode: pageKind(path),
        status: stats.status,
        requests: stats.requests,
        externalRequests: stats.externalRequests,
        scriptRequests: stats.scriptRequests,
        scriptParsedEvents: stats.scriptParsedEvents,
        scriptElements: stats.scriptElements,
        inlineEventHandlers: stats.inlineEventHandlers,
        pageErrors: stats.pageErrors,
        loadMs: stats.loadMs,
      });
    }
  }
  await Promise.all(workers.map((page) => worker(page)));
  for (const page of workers) {
    await page.close();
  }
  return results.sort((left, right) =>
    left.pagePath.localeCompare(right.pagePath),
  );
}

async function probeRawFragment(
  context: BrowserContext,
  baseUrl: string,
  rawSvg: string,
): Promise<FragmentDecision["rawProbe"]> {
  const page = await context.newPage();
  const blockedHosts = new Set<string>();
  let externalRequests = 0;
  page.on("request", (request) => {
    if (isExternalUrl(request.url(), baseUrl)) {
      externalRequests += 1;
      try {
        blockedHosts.add(new URL(request.url()).host);
      } catch {
        blockedHosts.add("invalid-url");
      }
    }
  });
  const html = `<!doctype html><html><body>${rawSvg}</body></html>`;
  await page.goto(
    `data:text/html;charset=utf-8,${encodeURIComponent(html)}`,
    { waitUntil: "load", timeout: 20_000 },
  );
  await page.waitForTimeout(350);
  const executed = await page
    .evaluate(() => {
      const global = globalThis as typeof globalThis & {
        __facilityPosterExecuted?: number;
        __facilityPosterLoaded?: number;
      };
      return (global.__facilityPosterExecuted ?? 0) + (global.__facilityPosterLoaded ?? 0);
    })
    .catch(() => 0);
  await page.close();
  return {
    externalRequests,
    scriptEvents: executed,
    blockedHosts: [...blockedHosts].sort(),
  };
}

async function measureFragment(
  page: Page,
  baseUrl: string,
  fragment: FragmentManifestEntry,
  assetPath: string,
  runId: string,
): Promise<{
  modes: ModeObservation[];
  rawSvg: string;
}> {
  await page.goto(
    `${baseUrl}/preview/${fragment.id}-audit.html?audit=${encodeURIComponent(runId)}&fragment=${fragment.id}`,
    { waitUntil: "load", timeout: 20_000 },
  );
  await ensureRendered(page);
  const modes: ModeObservation[] = [];
  const gridBuffer = await page
    .locator("#audit-grid")
    .screenshot({ animations: "disabled" });
  const grid = decodePng(gridBuffer);
  const scaleX = grid.width / 808;
  const scaleY = grid.height / 608;
  const reference = cropRaster(
    grid,
    0,
    0,
    Math.round(400 * scaleX),
    Math.round(300 * scaleY),
  );
  const referenceBBox = contentBBox(reference);
  for (const mode of ["external", "fragment", "inline"] as UseMode[]) {
    const offset =
      mode === "external"
        ? { x: 408, y: 0 }
        : mode === "fragment"
          ? { x: 0, y: 308 }
          : { x: 408, y: 308 };
    const actual = cropRaster(
      grid,
      Math.round(offset.x * scaleX),
      Math.round(offset.y * scaleY),
      Math.round(400 * scaleX),
      Math.round(300 * scaleY),
    );
    modes.push(
      measureMode(
        actual,
        reference,
        mode,
        fragment,
        assetPath,
        referenceBBox,
      ),
    );
  }
  const rawSvg = await readFile(
    resolve(process.cwd(), `fixtures/${fragment.svgFile}`),
    "utf8",
  );
  return { modes, rawSvg };
}

function decideFragment(args: {
  fragment: FragmentManifestEntry;
  manifest: CorpusManifest;
  modes: ModeObservation[];
  rawSvg: string;
  assetPath: string;
  rawProbe: FragmentDecision["rawProbe"] | undefined;
}): FragmentDecision {
  const { fragment, manifest, modes, rawSvg, assetPath, rawProbe } = args;
  const rejectionLocators: RejectionLocator[] = [];
  const sourceCheck = sourcePolicyCheck(
    fragment.declaredSource.uri,
    manifest,
  );
  const externalRefs = findExternalReferences(rawSvg);
  const activeContent = hasActiveContent(rawSvg);
  const sanitized = sanitizeSvg(rawSvg);
  const sanitizerFoundExternal =
    sanitized.removed.externalHrefs > 0 ||
    sanitized.removed.externalCssUrls > 0;
  const sanitizerFoundActive =
    sanitized.removed.scripts > 0 || sanitized.removed.eventHandlers > 0;
  const sourceHashMatches = sha256(rawSvg.replace(/\n$/, "")) === fragment.svgSha256;

  if (!sourceCheck.ok) {
    rejectionLocators.push({
      mode: "external",
      sourceLocator: fragment.declaredSource.uri,
      category: "external-source-out-of-bounds",
      metric: "same-origin-policy",
      measured: fragment.declaredSource.uri,
      threshold: `${manifest.sourcePolicy.origin}${manifest.sourcePolicy.pathPrefix}`,
      detail: sourceCheck.detail,
    });
  }
  if (!sourceHashMatches) {
    rejectionLocators.push({
      mode: "external",
      sourceLocator: assetPath,
      category: "external-source-out-of-bounds",
      metric: "source-integrity",
      measured: sha256(rawSvg.replace(/\n$/, "")),
      threshold: fragment.svgSha256,
      detail: "fragment source changed after the manifest hash was recorded",
    });
  }
  if (externalRefs.length > 0 || sanitizerFoundExternal) {
    rejectionLocators.push({
      mode: "inline",
      sourceLocator: externalRefs[0] ?? "svg[url(http...)]",
      category: "external-source-out-of-bounds",
      metric: "external-resource",
      measured: externalRefs.length + sanitized.removed.externalHrefs,
      threshold: 0,
      detail:
        "raw SVG contains an external host reference; it is removed from the published fragment",
    });
  }
  if (activeContent || sanitizerFoundActive) {
    rejectionLocators.push({
      mode: "inline",
      sourceLocator: /<script\b/i.test(rawSvg)
        ? "svg>script"
        : "svg[onload]",
      category: "external-source-out-of-bounds",
      metric: "active-content",
      measured: "script-or-event-handler",
      threshold: "none",
      detail:
        "raw SVG contains executable content; it is removed from the published fragment",
    });
  }

  const maxModeGeometryDelta = Math.max(
    0,
    ...modes.flatMap((left, leftIndex) =>
      modes
        .slice(leftIndex + 1)
        .map((right) => rectMaxDelta(left.contentBBox, right.contentBBox)),
    ),
  );
  const finiteGeometryDelta = Number.isFinite(maxModeGeometryDelta)
    ? maxModeGeometryDelta
    : 999;

  const worst = worstModeMode(modes);
  if (worst && rejectionLocators.length === 0) {
    if (!worst.rendered) {
      rejectionLocators.push({
        mode: worst.mode,
        sourceLocator: worst.sourceLocator,
        category: "fragment-reuse-presentation-deviation",
        metric: "outline-consistency",
        measured: 0,
        threshold: OUTLINE_MIN,
        detail: "the mode rendered no visible outline",
      });
    } else if (worst.outlineConsistency < OUTLINE_MIN) {
      rejectionLocators.push({
        mode: worst.mode,
        sourceLocator: worst.sourceLocator,
        category: "fragment-reuse-presentation-deviation",
        metric: "outline-consistency",
        measured: worst.outlineConsistency,
        threshold: OUTLINE_MIN,
        detail: "rendered outline differs from the expected presentation field",
      });
    }
    if (
      worst.rendered &&
      worst.legendConsistency < LEGEND_MIN
    ) {
      rejectionLocators.push({
        mode: worst.mode,
        sourceLocator: worst.sourceLocator,
        category: "fragment-reuse-presentation-deviation",
        metric: "legend-consistency",
        measured: worst.legendConsistency,
        threshold: LEGEND_MIN,
        detail: "rendered legend text pixels differ from the expected legend field",
      });
    }
    if (
      worst.geometryDeltaFromReference !== null &&
      worst.geometryDeltaFromReference > GEOMETRY_MAX_PX
    ) {
      rejectionLocators.push({
        mode: worst.mode,
        sourceLocator: worst.sourceLocator,
        category: "fragment-reuse-presentation-deviation",
        metric: "mode-geometry-delta",
        measured: round(worst.geometryDeltaFromReference, 4),
        threshold: GEOMETRY_MAX_PX,
        detail:
          "rendered geometry moved relative to the expected presentation baseline",
      });
    }
  }
  if (
    finiteGeometryDelta > GEOMETRY_MAX_PX &&
    rejectionLocators.every(
      (locator) => locator.metric !== "mode-geometry-delta",
    )
  ) {
    const candidate = worstModeMode(modes);
    rejectionLocators.push({
      mode: candidate?.mode ?? "fragment",
      sourceLocator: candidate?.sourceLocator ?? fragment.fragmentRef,
      category: "fragment-reuse-presentation-deviation",
      metric: "mode-geometry-delta",
      measured: round(finiteGeometryDelta, 4),
      threshold: GEOMETRY_MAX_PX,
      detail: "the three use modes do not share the same rendered geometry",
    });
  }

  const sourceRejection = rejectionLocators.some(
    (locator) => locator.category === "external-source-out-of-bounds",
  );
  const presentationRejection = rejectionLocators.some(
    (locator) => locator.category === "fragment-reuse-presentation-deviation",
  );
  const verdict = rejectionLocators.length > 0 ? "reject" : "release";
  const decisionBasis =
    verdict === "release"
      ? "same-origin-source-and-three-mode-render-match"
      : sourceRejection
        ? "external-source-out-of-bounds"
        : presentationRejection
          ? "fragment-reuse-presentation-deviation"
          : "external-source-out-of-bounds";

  const minOutlineConsistency = round(
    Math.min(...modes.map((mode) => mode.outlineConsistency)),
    4,
  );
  const minLegendConsistency = round(
    Math.min(...modes.map((mode) => mode.legendConsistency)),
    4,
  );
  return {
    fragmentId: fragment.id,
    family: fragment.family,
    title: fragment.title,
    publicAlias: `page-${fragment.id}`,
    verdict,
    trustedSource:
      verdict === "release" && sourceCheck.ok && sourceHashMatches
        ? {
            uri: assetPath,
            sha256: fragment.svgSha256,
            mode: "external",
          }
        : null,
    rejectionLocators,
    modes,
    maxModeGeometryDelta: round(finiteGeometryDelta, 4),
    minOutlineConsistency,
    minLegendConsistency,
    decisionBasis,
    rawProbe,
  };
}

export async function auditCorpus(options: AuditOptions): Promise<AuditResult> {
  const started = Date.now();
  const setupStarted = Date.now();
  const runId = createRunId();
  const context = await options.browser.newContext({
    viewport: { width: 1280, height: 900 },
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    serviceWorkers: "block",
    bypassCSP: false,
  });
  const externalRequestLog: string[] = [];
  await context.route("**/*", async (route) => {
    const url = route.request().url();
    if (isExternalUrl(url, options.baseUrl)) {
      externalRequestLog.push(url);
      await route.abort("blockedbyclient");
      return;
    }
    await route.continue();
  });

  const htmlFiles = (await listFilesRecursive(options.distDir))
    .filter(
      (file) =>
        file.endsWith(".html") && !file.endsWith("-audit.html"),
    )
    .map((file) => file.replace(`${options.distDir}/`, ""));

  const setupMs = Date.now() - setupStarted;
  const pageAuditStarted = Date.now();
  const pages = options.skipPageAudit
    ? []
    : await auditPageList(
        context,
        options.baseUrl,
        htmlFiles,
        options.concurrency,
        runId,
      );
  const pageAuditMs = Date.now() - pageAuditStarted;

  const decisions: FragmentDecision[] = [];
  const rawProbes: Record<string, FragmentDecision["rawProbe"]> = {};
  const workerCount = Math.max(1, options.concurrency);
  const workers: Page[] = [];
  for (let index = 0; index < workerCount; index += 1) {
    workers.push(await context.newPage());
  }
  let cursor = 0;
  const fragments = options.manifest.fragments;
  const assembled: Array<{
    fragment: FragmentManifestEntry;
    modes: ModeObservation[];
    rawSvg: string;
  }> = [];
  const fragmentMeasureStarted = Date.now();
  async function measureWorker(page: Page): Promise<void> {
    while (true) {
      const index = cursor;
      cursor += 1;
      if (index >= fragments.length) {
        return;
      }
      const fragment = fragments[index]!;
      const measured = await measureFragment(
        page,
        options.baseUrl,
        fragment,
        `/assets/fragments/${fragment.id}.svg`,
        runId,
      );
      assembled.push({
        fragment,
        modes: measured.modes,
        rawSvg: measured.rawSvg,
      });
    }
  }
  await Promise.all(workers.map((page) => measureWorker(page)));
  for (const page of workers) {
    await page.close();
  }
  const fragmentMeasureMs = Date.now() - fragmentMeasureStarted;

  const rawProbeStarted = Date.now();
  const probeContext = await options.browser.newContext({
    viewport: { width: 1280, height: 900 },
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    serviceWorkers: "block",
  });
  await probeContext.route("**/*", async (route) => {
    const url = route.request().url();
    if (isExternalUrl(url, options.baseUrl)) {
      await route.abort("blockedbyclient");
      return;
    }
    await route.continue();
  });
  for (const item of assembled.sort((left, right) =>
    left.fragment.id.localeCompare(right.fragment.id),
  )) {
    let rawProbe: FragmentDecision["rawProbe"] | undefined;
    if (
      options.probeRaw &&
      (hasActiveContent(item.rawSvg) ||
        findExternalReferences(item.rawSvg).length > 0)
    ) {
      rawProbe = await probeRawFragment(
        probeContext,
        options.baseUrl,
        item.rawSvg,
      );
      rawProbes[item.fragment.id] = rawProbe;
    }
    decisions.push(
      decideFragment({
        fragment: item.fragment,
        manifest: options.manifest,
        modes: item.modes,
        rawSvg: item.rawSvg,
        assetPath: `/assets/fragments/${item.fragment.id}.svg`,
        rawProbe,
      }),
    );
  }
  await probeContext.close();
  const rawProbeMs = Date.now() - rawProbeStarted;

  const outOfBounds = decisions.flatMap((decision) =>
    decision.rejectionLocators
      .filter(
        (locator) => locator.category === "external-source-out-of-bounds",
      )
      .map((locator) => ({
        fragmentId: decision.fragmentId,
        mode: locator.mode,
        source: locator.sourceLocator,
        category: locator.category,
      })),
  );
  const totals = {
    pages: pages.length,
    requests: pages.reduce((sum, page) => sum + page.requests, 0),
    externalRequests: pages.reduce(
      (sum, page) => sum + page.externalRequests,
      0,
    ),
    scriptRequests: pages.reduce(
      (sum, page) => sum + page.scriptRequests,
      0,
    ),
    scriptParsedEvents: pages.reduce(
      (sum, page) => sum + page.scriptParsedEvents,
      0,
    ),
    scriptElements: pages.reduce(
      (sum, page) => sum + page.scriptElements,
      0,
    ),
    inlineEventHandlers: pages.reduce(
      (sum, page) => sum + page.inlineEventHandlers,
      0,
    ),
    pageErrors: pages.reduce((sum, page) => sum + page.pageErrors, 0),
  };
  const session: SessionAudit = {
    schemaVersion: 1,
    runId,
    startedAt: nowIso(),
    baseUrl: options.baseUrl,
    chromium: {
      version: options.browser.version(),
      executablePath:
        options.executablePath ?? "resolved-by-playwright-or-feedback-cache",
      librariesPath:
        options.librariesPath ??
        "runtime/chromium-libs/usr/lib/x86_64-linux-gnu",
    },
    viewport: { width: 1280, height: 900 },
    coldCache: {
      freshContext: true,
      serviceWorkersBlocked: true,
      cacheBustQuery: true,
      responseCacheControl: "no-store",
    },
    pages,
    totals,
    externalUrls: [...new Set(externalRequestLog)],
    elapsedMs: Date.now() - started,
  };
  await context.close();
  return {
    runId,
    decisions,
    session,
    outOfBounds,
    elapsedMs: Date.now() - started,
    phaseMs: {
      setupMs,
      pageAuditMs,
      fragmentMeasureMs,
      rawProbeMs,
    },
  };
}

export function decisionFingerprint(decision: FragmentDecision): string {
  return JSON.stringify({
    fragmentId: decision.fragmentId,
    verdict: decision.verdict,
    trustedSource: decision.trustedSource,
    rejectionLocators: decision.rejectionLocators,
    maxModeGeometryDelta: decision.maxModeGeometryDelta,
    minOutlineConsistency: decision.minOutlineConsistency,
    minLegendConsistency: decision.minLegendConsistency,
    decisionBasis: decision.decisionBasis,
    modes: decision.modes.map((mode) => ({
      mode: mode.mode,
      rendered: mode.rendered,
      outlineConsistency: mode.outlineConsistency,
      legendConsistency: mode.legendConsistency,
      contentBBox: mode.contentBBox,
      geometryDeltaFromReference: mode.geometryDeltaFromReference,
      verdict: mode.verdict,
    })),
  });
}

export function compareDecisions(
  left: FragmentDecision[],
  right: FragmentDecision[],
): { identical: boolean; differences: string[] } {
  const differences: string[] = [];
  const leftById = new Map(left.map((decision) => [decision.fragmentId, decision]));
  const rightById = new Map(right.map((decision) => [decision.fragmentId, decision]));
  const ids = [...new Set([...leftById.keys(), ...rightById.keys()])].sort();
  for (const id of ids) {
    const leftDecision = leftById.get(id);
    const rightDecision = rightById.get(id);
    if (!leftDecision || !rightDecision) {
      differences.push(`${id}: missing in one run`);
      continue;
    }
    if (decisionFingerprint(leftDecision) !== decisionFingerprint(rightDecision)) {
      differences.push(`${id}: decision fields differ`);
    }
  }
  return { identical: differences.length === 0, differences };
}

export function falsePositiveRate(
  decisions: FragmentDecision[],
  reference: Array<{ fragmentId: string; verdict: "release" | "reject" }>,
): {
  legitimateRejected: number;
  legitimateTotal: number;
  rate: number;
  rejectedLegitimateIds: string[];
} {
  const referenceById = new Map(
    reference.map((item) => [item.fragmentId, item.verdict]),
  );
  let legitimateTotal = 0;
  let legitimateRejected = 0;
  const rejectedLegitimateIds: string[] = [];
  for (const decision of decisions) {
    if (referenceById.get(decision.fragmentId) === "release") {
      legitimateTotal += 1;
      if (decision.verdict === "reject") {
        legitimateRejected += 1;
        rejectedLegitimateIds.push(decision.fragmentId);
      }
    }
  }
  return {
    legitimateRejected,
    legitimateTotal,
    rate: ratio(legitimateRejected, legitimateTotal),
    rejectedLegitimateIds,
  };
}
