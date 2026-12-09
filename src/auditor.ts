import { join, relative, resolve } from "node:path";
import { chromium, type Browser, type BrowserContext, type Page } from "playwright";
import { canonicalizeBatch, hostileCodes, type CanonicalBatch } from "./batch.js";
import { canonicalWebUrl } from "./security.js";
import {
  auditArtifacts,
  readManifest,
  type ArtifactAuditResult,
  type PublishManifest,
} from "./artifact-audit.js";
import { parseAxSnapshot, type CdpAxNode } from "./ax.js";
 import { buildDecisions } from "./decisions.js";
import { writeBoundedArchive, MAX_ARCHIVE_BYTES, MAX_ARCHIVE_RUNS } from "./archive.js";
import { BrowserMemorySampler, chromiumPidBaseline } from "./process-metrics.js";
import { startStaticHost } from "./static-server.js";
import { expectedControls, expectedHeadings, expectedImages, expectedLists, serializeListSignatures, stableSignature } from "./structure.js";
import { stableStringify } from "./canonical.js";
import type {
  AuditArchive,
  AuditReport,
  BandwidthProfile,
  Manuscript,
  ProbeConfig,
  SessionEvidence,
  ViewportProfile,
} from "./types.js";

export const MAX_BROWSER_RSS_MIB = 1536;
export const MAX_WALL_RATIO = 2;
export const MAX_FALSE_RETURN_RATE = 0.02;

const VIEWPORTS: ViewportProfile[] = [
  { id: "tablet", label: "平板 768×1024", width: 768, height: 1024 },
  { id: "desktop", label: "常规 1440×900", width: 1440, height: 900 },
];

const BANDWIDTHS: BandwidthProfile[] = [
  {
    id: "constrained",
    label: "受限 384 Kbps / 150 ms",
    latencyMs: 150,
    downloadKbps: 384,
    uploadKbps: 384,
  },
  {
    id: "broadband",
    label: "宽带 25 Mbps / 20 ms",
    latencyMs: 20,
    downloadKbps: 25_000,
    uploadKbps: 25_000,
  },
];

export const PROBE_CONFIGS: ProbeConfig[] = VIEWPORTS.flatMap((viewport) =>
  BANDWIDTHS.map((bandwidth) => ({
    id: `${viewport.id}-${bandwidth.id}`,
    viewport,
    bandwidth,
  })),
);

export interface AuditOptions {
  rootDir?: string;
  distDir?: string;
  archiveDir?: string;
  batch?: Manuscript[];
  writeArchive?: boolean;
}

export interface AuditResult {
  report: AuditReport;
  archive: AuditArchive;
  canonicalBatch: CanonicalBatch;
  artifactAudit: ArtifactAuditResult;
  manifest: PublishManifest;
}

export async function runAudit(options: AuditOptions = {}): Promise<AuditResult> {
  const rootDir = resolve(options.rootDir ?? process.cwd());
  const distDir = resolve(options.distDir ?? join(rootDir, "dist"));
  const archiveDir = resolve(options.archiveDir ?? join(rootDir, "artifacts", "observations"));
  const canonical = canonicalizeBatch(options.batch ?? []);
  const { manifest, manifestSha256 } = readManifest(distDir);
  if (manifest.pages.length !== canonical.manuscripts.length) {
    throw new Error("Build manifest does not match the audited batch");
  }
  const artifactAudit = auditArtifacts(distDir, manifest);
  const host = await startStaticHost(distDir);
  const baselinePids = chromiumPidBaseline();
  const launchStarted = performance.now();
  const browser = await launchChromium(rootDir);
  const sampler = new BrowserMemorySampler(baselinePids);
  sampler.start();

  const sessions: SessionEvidence[] = [];
  try {
    for (const config of PROBE_CONFIGS) {
      const context = await browser.newContext({
        viewport: { width: config.viewport.width, height: config.viewport.height },
        deviceScaleFactor: 1,
        reducedMotion: "reduce",
      });
      const page = await context.newPage();
      const cdp = await context.newCDPSession(page);
      await configureNetwork(cdp, config.bandwidth);
      await cdp.send("Accessibility.enable");

      for (const manuscript of canonical.manuscripts) {
        sessions.push(
          await auditOnePage({
            page,
            cdp,
            host,
            manifest,
            manifestSha256,
            manuscript,
            config,
          }),
        );
      }
      await context.close();
    }
  } finally {
    await browser.close();
    await host.close();
  }

  const peakBrowserRssMiB = sampler.stop();
  const auditWallMs = performance.now() - launchStarted;
  const baselineWallMs = sessions.reduce((total, session) => total + session.pageLoadMs, 0);
  const wallRatio = baselineWallMs === 0 ? 0 : auditWallMs / baselineWallMs;
  const verdict = buildDecisions({
    manuscripts: canonical.manuscripts,
    pages: manifest.pages,
    sessions,
    artifactAudit,
    capReached: canonical.capReached,
  });

  const archive: AuditArchive = {
    schemaVersion: "1",
    buildId: manifest.buildId,
    sourceDigest: manifest.sourceDigest,
    generatedAt: new Date().toISOString(),
    servedFrom: "dist",
    manifestSha256,
    sessions,
    archiveBudget: {
      maxRuns: MAX_ARCHIVE_RUNS,
      maxBytes: MAX_ARCHIVE_BYTES,
    },
  };
  let archivePath = "";
  let archiveBytes = Buffer.byteLength(`${stableStringify(archive)}\n`);
  if (options.writeArchive !== false) {
    const written = writeBoundedArchive(archiveDir, archive);
    archivePath = relative(rootDir, written.path);
    archiveBytes = written.bytes;
  }

  const report: AuditReport = {
    ...verdict,
    buildId: manifest.buildId,
    sourceDigest: manifest.sourceDigest,
    runMetadata: {
      generatedAt: archive.generatedAt,
      auditWallMs: Math.round(auditWallMs),
      baselineWallMs: Math.round(baselineWallMs),
      wallRatio: Number(wallRatio.toFixed(3)),
      peakBrowserRssMiB: Number(peakBrowserRssMiB.toFixed(1)),
      maxBrowserRssMiB: MAX_BROWSER_RSS_MIB,
      archivePath,
      archiveBytes,
      newlyPublishedCount: 0,
      duplicateSuppressedCount: canonical.duplicateCount,
    },
    probeConfigs: PROBE_CONFIGS,
    sessions,
    artifactAudit,
  };

  report.falseReturnRate = calculateFalseReturnRate(canonical, verdict.decisions);
  if (
    wallRatio > MAX_WALL_RATIO ||
    peakBrowserRssMiB > MAX_BROWSER_RSS_MIB ||
    report.falseReturnRate > MAX_FALSE_RETURN_RATE
  ) {
    report.decision = "return";
  }

  return {
    report,
    archive,
    canonicalBatch: canonical,
    artifactAudit,
    manifest,
  };
}

async function launchChromium(rootDir: string): Promise<Browser> {
  const libDir = join(rootDir, "runtime", "chromium-libs", "usr", "lib", "x86_64-linux-gnu");
  const current = process.env.LD_LIBRARY_PATH ?? "";
  const env = {
    ...process.env,
    LD_LIBRARY_PATH: current ? `${libDir}:${current}` : libDir,
  };
  return chromium.launch({
    headless: true,
    env,
    args: ["--disable-background-networking", "--disable-component-update", "--no-first-run"],
  });
}

async function configureNetwork(
  cdp: Awaited<ReturnType<BrowserContext["newCDPSession"]>>,
  bandwidth: BandwidthProfile,
): Promise<void> {
  await cdp.send("Network.enable");
  await cdp.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: bandwidth.latencyMs,
    downloadThroughput: Math.floor((bandwidth.downloadKbps * 1024) / 8),
    uploadThroughput: Math.floor((bandwidth.uploadKbps * 1024) / 8),
    connectionType: "wifi",
  });
}

interface PageAuditArguments {
  page: Page;
  cdp: Awaited<ReturnType<BrowserContext["newCDPSession"]>>;
  host: Awaited<ReturnType<typeof startStaticHost>>;
  manifest: PublishManifest;
  manifestSha256: string;
  manuscript: Manuscript;
  config: ProbeConfig;
}

async function auditOnePage(args: PageAuditArguments): Promise<SessionEvidence> {
  const { page, cdp, host, manifest, manuscript, config } = args;
  const pageInfo = manifest.pages.find(
    (pageEntry) => pageEntry.manuscriptId === manuscript.id,
  );
  if (!pageInfo) {
    throw new Error(`No manifest page for ${manuscript.id}`);
  }

  let externalRequestCount = 0;
  let sameOriginRequestCount = 0;
  const requestHandler = (request: { url(): string }): void => {
    try {
      const parsed = new URL(request.url());
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
        return;
      }
      if (parsed.origin === host.origin) {
        sameOriginRequestCount += 1;
      } else {
        externalRequestCount += 1;
      }
    } catch {
      return;
    }
  };
  page.on("request", requestHandler);
  externalRequestCount = 0;
  sameOriginRequestCount = 0;

  const started = performance.now();
  const response = await page.goto(`${host.origin}${pageInfo.path}`, {
    waitUntil: "load",
    timeout: 30_000,
  });
  const pageLoadMs = performance.now() - started;
  await page.waitForTimeout(5);
  const responseStatus = response?.status() ?? 0;
  const served = host.latestRecord(pageInfo.path);
  const pageMeta = await page.evaluate(() => ({
    buildId:
      document.querySelector<HTMLMetaElement>('meta[name="publish-build-id"]')?.content ?? "",
    pageId:
      document.querySelector<HTMLMetaElement>('meta[name="publish-page-id"]')?.content ?? "",
  }));
  const provenanceMatched =
    responseStatus === 200 &&
    served?.status === 200 &&
    served.sha256 === pageInfo.sha256 &&
    pageMeta.buildId === manifest.buildId &&
    pageMeta.pageId === pageInfo.publicationId;

  const axResult = (await cdp.send("Accessibility.getFullAXTree")) as {
    nodes: CdpAxNode[];
  };
  const ax = parseAxSnapshot(axResult.nodes);
  const scriptSurface = await page.evaluate(() => {
    let inlineEventAttributes = 0;
    let javascriptUrls = 0;
    for (const element of Array.from(document.querySelectorAll("*"))) {
      for (const attribute of Array.from(element.attributes)) {
        if (/^on/i.test(attribute.name)) {
          inlineEventAttributes += 1;
        }
        if (
          ["href", "src", "action", "formaction"].includes(attribute.name.toLowerCase()) &&
          attribute.value.trim().toLowerCase().startsWith("javascript:")
        ) {
          javascriptUrls += 1;
        }
      }
    }
    const csp = document.querySelector<HTMLMetaElement>(
      'meta[http-equiv="Content-Security-Policy"]',
    )?.content ?? "";
    return {
      scriptElements: document.querySelectorAll("script").length,
      inlineEventAttributes,
      javascriptUrls,
      cspScriptRestricted: /script-src\s+'none'/i.test(csp),
    };
  });

  const expectedImageBlocks = expectedImages(manuscript);
  const expectedControlBlocks = expectedControls(manuscript);
  const a11yNames: SessionEvidence["a11yNames"] = [];
  for (let index = 0; index < expectedImageBlocks.length; index += 1) {
    a11yNames.push({
      kind: "image",
      expected: expectedImageBlocks[index]?.alt ?? "",
      actual: ax.images[index]?.name ?? "",
    });
  }
  for (let index = 0; index < expectedControlBlocks.length; index += 1) {
    a11yNames.push({
      kind: "control",
      expected: expectedControlBlocks[index]?.label ?? "",
      actual: ax.controls[index]?.name ?? "",
    });
  }
  const expectedHeadingJson = stableSignature(expectedHeadings(manuscript));
  const expectedListJson = serializeListSignatures(expectedLists(manuscript));

  const externalExpected = manuscript.links.filter((link) => link.kind === "external");
  const externalLinks: SessionEvidence["externalLinks"] = [];
  for (const link of externalExpected) {
    const locator = page.locator(`a[data-link-id="${cssAttributeValue(link.id)}"]`);
    let actual = "";
    try {
      actual = await locator.first().evaluate(
        (element) => (element as HTMLAnchorElement).href,
      );
    } catch {
      actual = "";
    }
    const expected = canonicalWebUrl(link.href) ?? "";
    externalLinks.push({ expected, actual, matched: actual === expected });
  }

  const internalExpected = manuscript.links.filter((link) => link.kind === "internal");
  const internalLinks: SessionEvidence["internalLinks"] = [];
  for (const link of internalExpected) {
    const targetId = link.targetId ?? link.href.replace(/^#/, "");
    let hashAfterClick = "";
    let targetVisible = false;
    let clicked = false;
    try {
      const locator = page.locator(`a[data-link-id="${cssAttributeValue(link.id)}"]`);
      await locator.first().click({ timeout: 10_000 });
      clicked = true;
      hashAfterClick = new URL(page.url()).hash;
      targetVisible = await page.evaluate((id) => {
        const target = document.getElementById(id);
        if (!target) {
          return false;
        }
        const rect = target.getBoundingClientRect();
        return rect.bottom >= 0 && rect.top <= window.innerHeight;
      }, targetId);
    } catch {
      clicked = false;
    }
    const expectedHash = `#${encodeURIComponent(targetId)}`;
    internalLinks.push({
      targetId,
      hashAfterClick,
      targetVisible,
      matched: clicked && hashAfterClick === expectedHash && targetVisible,
    });
  }

  const imageNamesComplete =
    ax.images.length === expectedImageBlocks.length &&
    expectedImageBlocks.every(
      (image, index) =>
        image.alt.trim() !== "" &&
        (ax.images[index]?.name ?? "").trim() === image.alt.trim(),
    );
  const controlNamesComplete =
    ax.controls.length === expectedControlBlocks.length &&
    expectedControlBlocks.every(
      (control, index) =>
        control.label.trim() !== "" &&
        (ax.controls[index]?.name ?? "").trim() === control.label.trim(),
    );
  const headingsMatch = stableSignature(ax.headings) === expectedHeadingJson;
  const listsMatch = ax.listOutline === expectedListJson;
  const linksMatch =
    externalLinks.every((link) => link.matched) &&
    internalLinks.every((link) => link.matched);
  const securityClean =
    scriptSurface.scriptElements === 0 &&
    scriptSurface.inlineEventAttributes === 0 &&
    scriptSurface.javascriptUrls === 0 &&
    scriptSurface.cspScriptRestricted &&
    externalRequestCount === 0;

  page.off("request", requestHandler);
  return {
    configId: config.id,
    viewport: config.viewport.id,
    bandwidth: config.bandwidth.id,
    manuscriptId: manuscript.id,
    pageSha256: pageInfo.sha256,
    provenanceMatched,
    a11yNames,
    headings: ax.headings,
    listOutline: ax.listOutline,
    expectedListOutline: expectedListJson,
    internalLinks,
    externalLinks,
    scriptElements: scriptSurface.scriptElements,
    inlineEventAttributes: scriptSurface.inlineEventAttributes,
    javascriptUrls: scriptSurface.javascriptUrls,
    cspScriptRestricted: scriptSurface.cspScriptRestricted,
    scriptExecutionEventCount:
      scriptSurface.scriptElements +
      scriptSurface.inlineEventAttributes +
      scriptSurface.javascriptUrls,
    externalRequestCount,
    sameOriginRequestCount,
    pageLoadMs,
    passed:
      provenanceMatched &&
      imageNamesComplete &&
      controlNamesComplete &&
      headingsMatch &&
      listsMatch &&
      linksMatch &&
      securityClean,
  };
}

function cssAttributeValue(value: string): string {
  return value.replaceAll("\\", "\\\\").replaceAll('"', '\\"');
}

function calculateFalseReturnRate(
  canonical: CanonicalBatch,
  decisions: AuditReport["decisions"],
): number {
  const compliant = canonical.manuscripts.filter(
    (manuscript) => hostileCodes(manuscript).length === 0,
  );
  if (compliant.length === 0) {
    return 0;
  }
  const decisionById = new Map(decisions.map((decision) => [decision.manuscriptId, decision]));
  const falseReturns = compliant.filter(
    (manuscript) => decisionById.get(manuscript.id)?.disposition === "return",
  ).length;
  return Number((falseReturns / compliant.length).toFixed(4));
}
