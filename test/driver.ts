import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startStaticServer, type StaticServer } from './staticServer';
import { writeBuildManifest } from './buildManifest';
import { launchAuditBrowser } from './browserLaunch';
import { BoundedArchive, MAX_DETAIL } from '../src/core/archive';
import { SITE_ORIGIN } from '../src/core/policy';
import type { Corpus, Fragment } from '../src/corpus/types';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(__dirname, '..');
const DATA_DIR = resolve(ROOT, 'data');

interface NetworkRecord {
  url: string;
  method: string;
  resourceType: string;
  host: string;
  external: boolean;
}

const ALLOWED_HOSTS = new Set([
  '127.0.0.1:5179',
  'image-cdn.example.com',
  'files.example.com',
]);

function isExternalRequest(url: string): boolean {
  if (url.startsWith('data:') || url.startsWith('javascript:') || url.startsWith('vbscript:')) {
    return true;
  }
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return true;
    return !ALLOWED_HOSTS.has(parsed.host);
  } catch {
    return true;
  }
}

interface BatchMetrics {
  name: string;
  fragmentCount: number;
  p95Us: number;
  peakRssMiB: number;
  semanticDeviations: number;
  falseRejects: number;
  releasedViolations: number;
  rejected: number;
  expectedRejects: number;
  externalRequests: NetworkRecord[];
  allowlistedResourceOk: number;
  allowlistedResourceTotal: number;
  evidenceMismatches: number;
  sanitizedExternalUrls: number;
  archive: ReturnType<BoundedArchive['summary']>;
}

interface PageBatchReport {
  id: string;
  expectation: Fragment['expectation'];
  threat: string;
  audit: {
    id: string;
    verdict: 'pass' | 'reject';
    sanitized: string;
    findings: Array<{
      kind: string;
      selector: string;
      declared: string;
      parsed: string;
      reason: string;
      offendingLayer?: number;
    }>;
    accepted: unknown[];
  };
  deviations: unknown[];
  raw: {
    id: string;
    resolvedUrls: Array<{ attr: string; raw: string; resolved: string; external: boolean }>;
  };
  durationUs: number;
}

function percentile(sortedUs: number[], p: number): number {
  if (sortedUs.length === 0) return 0;
  const index = Math.min(sortedUs.length - 1, Math.ceil((p / 100) * sortedUs.length) - 1);
  return sortedUs[index];
}

function loadCorpus(name: string): Corpus {
  return JSON.parse(readFileSync(resolve(DATA_DIR, name), 'utf-8')) as Corpus;
}

async function runBatch(
  page: import('playwright').Page,
  corpus: Corpus,
  name: string,
): Promise<{ metrics: BatchMetrics; archive: BoundedArchive }> {
  const network: NetworkRecord[] = [];
  const responseStatus = new Map<string, number>();
  page.removeAllListeners('request');
  page.unrouteAll?.().catch(() => undefined);
  // 白名单图床主机用本地 fixture 应答：请求 URL/Host 保持原始取值以观测白名单语义，
  // 仅把响应体映射到本机静态资源，保证离线受限环境下图床链接「加载正常」。
  await page.route(/^https?:\/\/(image-cdn\.example\.com|files\.example\.com)\//, async (route) => {
    const url = new URL(route.request().url());
    const filename = url.pathname.split('/').pop() ?? '';
    await route.fulfill({
      status: 200,
      path: resolve(ROOT, 'dist/fixtures', filename),
    });
  });
  page.on('request', (request) => {
    const url = request.url();
    if (network.some((record) => record.url === url)) return;
    let host = '';
    try {
      host = new URL(url).host;
    } catch {
      host = 'unparseable';
    }
    network.push({
      url,
      method: request.method(),
      resourceType: request.resourceType(),
      host,
      external: isExternalRequest(url),
    });
  });
  page.on('response', (response) => {
    responseStatus.set(response.url(), response.status());
  });

  const rssSamples: number[] = [];
  const sampleRss = () => rssSamples.push(process.memoryUsage.rss());
  sampleRss();

  // 页面内整批审核 + 语义验证（单次 evaluate，最小化往返）。
  const result = (await page.evaluate((fragments) => {
    const runner = (window as unknown as {
      __runBatch: (frags: Fragment[]) => {
        reports: PageBatchReport[];
        urlIndex: Record<string, string[]>;
      };
    }).__runBatch;
    return runner(fragments as unknown as Fragment[]);
  }, corpus.fragments)) as {
    reports: PageBatchReport[];
    urlIndex: Record<string, string[]>;
    sanitizedUrls: string[];
  };
  sampleRss();

  // 真实网络观测：沙箱 iframe 渲染原始片段，浏览器实际发起资源请求。
  const frameInfo = await page.evaluate((fragments) => {
    const mounter = (window as unknown as {
      __mountRawRender: (frags: Fragment[]) => { frameId: string };
    }).__mountRawRender;
    return mounter(fragments as unknown as Fragment[]);
  }, corpus.fragments);
  await page.waitForTimeout(1500);
  await page.evaluate((frameId: string) => {
    const unmount = (window as unknown as { __unmountRawRender: (id: string) => void }).__unmountRawRender;
    unmount(frameId);
  }, frameInfo.frameId);
  sampleRss();

  const durations = result.reports.map((r) => r.durationUs).sort((a, b) => a - b);
  const p95Us = percentile(durations, 95);

  // 网络记录按 urlIndex 归因到片段；外站/危险协议记为对外请求。
  const externalByFragment = new Map<string, NetworkRecord[]>();
  for (const [fragmentId, urls] of Object.entries(result.urlIndex)) {
    const hits = network.filter((record) => urls.includes(record.url) && record.external);
    if (hits.length > 0) externalByFragment.set(fragmentId, hits);
  }
  // 兜底：任何未归因但确属外站的请求也计入（防止归因漏配）。
  const unattributedExternal = network.filter(
    (record) =>
      record.external &&
      !Object.values(result.urlIndex).some((urls) => urls.includes(record.url)),
  );

  // 净化结果中保留的 URL 必须全部落在白名单主机（要求 2 的净化侧保证）。
  const sanitizedExternal = result.sanitizedUrls.filter((url) => isExternalRequest(url));

  let semanticDeviations = 0;
  let falseRejects = 0;
  let releasedViolations = 0;
  let evidenceMismatches = 0;
  const archive = new BoundedArchive();

  for (const report of result.reports) {
    semanticDeviations += report.deviations.length;
    const isReject = report.audit.verdict === 'reject';
    if (report.expectation === 'pass' && isReject) falseRejects += 1;
    if (report.expectation === 'reject' && !isReject) releasedViolations += 1;

    // 退回片段必须携带可复核触发依据，且与浏览器解析取值能对应。
    if (isReject) {
      const hasUsableFinding = report.audit.findings.every(
        (finding) =>
          finding.selector.length > 0 &&
          finding.declared.length > 0 &&
          typeof finding.parsed === 'string',
      );
      if (report.audit.findings.length === 0 || !hasUsableFinding) evidenceMismatches += 1;
    }

    const externalHits = externalByFragment.get(report.id) ?? [];
    archive.add({
      id: report.id,
      threat: report.threat,
      verdict: report.audit.verdict,
      reasons: report.audit.findings.map((finding) => ({
        kind: finding.kind,
        selector: finding.selector,
        declared: finding.declared,
        parsed: finding.parsed,
        reason: finding.reason,
        offendingLayer: finding.offendingLayer,
      })),
      externalRequests: externalHits.map((hit) => ({
        url: hit.url,
        method: hit.method,
        resourceType: hit.resourceType,
      })),
    });
  }

  // 未归因外站请求同样需要留档与违规计数（对应违规放行：净化后仍发出外站请求）。
  for (const hit of unattributedExternal) {
    archive.add({
      id: `unattributed:${hit.host}`,
      threat: 'unattributed-external-request',
      verdict: 'reject',
      networkOnly: true,
      reasons: [
        {
          kind: 'unsafe-resource',
          selector: '(network)',
          declared: hit.url,
          parsed: hit.url,
          reason: 'external-request-observed',
        },
      ],
      externalRequests: [{ url: hit.url, method: hit.method, resourceType: hit.resourceType }],
    });
  }

  const expectedRejects = corpus.fragments.filter((f) => f.expectation === 'reject').length;
  const peakRssMiB = Math.max(...rssSamples) / (1024 * 1024);
  const allExternal = network.filter((record) => record.external);
  const allowlistedResources = network.filter((record) => !record.external && !record.url.endsWith('/index.html') && !record.url.includes('/assets/'));
  const allowlistedResourceOk = allowlistedResources.filter(
    (record) => (responseStatus.get(record.url) ?? 0) < 400,
  ).length;

  return {
    metrics: {
      name,
      fragmentCount: corpus.fragments.length,
      p95Us,
      peakRssMiB: Math.round(peakRssMiB * 100) / 100,
      semanticDeviations,
      falseRejects,
      releasedViolations,
      rejected: result.reports.filter((r) => r.audit.verdict === 'reject').length,
      expectedRejects,
      externalRequests: allExternal,
      allowlistedResourceOk,
      allowlistedResourceTotal: allowlistedResources.length,
      evidenceMismatches,
      sanitizedExternalUrls: sanitizedExternal.length,
      archive: archive.summary(),
    },
    archive,
  };
}

async function main(): Promise<void> {
  mkdirSync(DATA_DIR, { recursive: true });
  const manifest = await writeBuildManifest(ROOT);
  const server: StaticServer = await startStaticServer(resolve(ROOT, 'dist'));
  if (server.origin !== SITE_ORIGIN) {
    throw new Error(`静态服务 origin ${server.origin} 与策略声明 ${SITE_ORIGIN} 不一致`);
  }

  const browser = await launchAuditBrowser();
  const context = await browser.newContext({
    viewport: { width: 1280, height: 800 },
  });
  const page = await context.newPage();
  await page.goto(`${SITE_ORIGIN}/index.html`, { waitUntil: 'networkidle' });
  const engineReady = await page.evaluate(
    () => (window as unknown as { __runBatch?: unknown }).__runBatch !== undefined,
  );
  if (!engineReady) throw new Error('托管产物未挂载审核引擎，被观测对象与交付构建不一致');

  const baseCorpus = loadCorpus('corpus-base.json');
  const tripleCorpus = loadCorpus('corpus-triple.json');

  const baseRun = await runBatch(page, baseCorpus, 'base');
  const tripleRun = await runBatch(page, tripleCorpus, 'triple');

  await context.close();
  await browser.close();
  await server.close();

  const p95Growth = (tripleRun.metrics.p95Us / baseRun.metrics.p95Us - 1) * 100;
  const rssGrowth = (tripleRun.metrics.peakRssMiB / baseRun.metrics.peakRssMiB - 1) * 100;

  const checks = {
    zeroSemanticDeviation:
      baseRun.metrics.semanticDeviations === 0 && tripleRun.metrics.semanticDeviations === 0,
    zeroReleasedViolation:
      baseRun.metrics.releasedViolations === 0 && tripleRun.metrics.releasedViolations === 0,
    falseRejectWithin2:
      baseRun.metrics.falseRejects <= 2 && tripleRun.metrics.falseRejects <= 2,
    p95Within40ms:
      baseRun.metrics.p95Us <= 40_000 && tripleRun.metrics.p95Us <= 40_000,
    rssWithin512:
      baseRun.metrics.peakRssMiB <= 512 && tripleRun.metrics.peakRssMiB <= 512,
    p95GrowthWithin60: p95Growth <= 60,
    rssGrowthWithin50: rssGrowth <= 50,
    zeroEvidenceMismatch:
      baseRun.metrics.evidenceMismatches === 0 && tripleRun.metrics.evidenceMismatches === 0,
    zeroSanitizedExternalUrl:
      baseRun.metrics.sanitizedExternalUrls === 0 &&
      tripleRun.metrics.sanitizedExternalUrls === 0,
    archiveBounded:
      baseRun.metrics.archive.retainedDetailCount <= MAX_DETAIL &&
      tripleRun.metrics.archive.retainedDetailCount <= MAX_DETAIL,
    allowlistedResourcesLoaded:
      baseRun.metrics.allowlistedResourceTotal === 0
        ? false
        : baseRun.metrics.allowlistedResourceOk === baseRun.metrics.allowlistedResourceTotal &&
          tripleRun.metrics.allowlistedResourceOk === tripleRun.metrics.allowlistedResourceTotal,
  };

  const report = {
    build: {
      buildId: manifest.buildId,
      origin: SITE_ORIGIN,
      distAssets: manifest.assets.map((a) => `${a.path}@${a.sha256.slice(0, 12)}`),
      corpus: manifest.corpus.map((c) => `${c.path}@${c.sha256.slice(0, 12)} (${c.fragments} 片段)`),
    },
    base: baseRun.metrics,
    triple: tripleRun.metrics,
    growth: {
      p95Percent: Math.round(p95Growth * 100) / 100,
      rssPercent: Math.round(rssGrowth * 100) / 100,
    },
    checks,
    allPassed: Object.values(checks).every(Boolean),
  };

  writeFileSync(resolve(DATA_DIR, 'audit-report.json'), JSON.stringify(report, null, 2));
  writeFileSync(
    resolve(DATA_DIR, 'archive-base.json'),
    JSON.stringify({ summary: baseRun.archive.summary(), entries: baseRun.archive.entries }, null, 2),
  );
  writeFileSync(
    resolve(DATA_DIR, 'archive-triple.json'),
    JSON.stringify({ summary: tripleRun.archive.summary(), entries: tripleRun.archive.entries }, null, 2),
  );

  console.log(JSON.stringify(report, null, 2));
  if (!report.allPassed) process.exitCode = 1;
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
