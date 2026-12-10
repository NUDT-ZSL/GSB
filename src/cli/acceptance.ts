import { spawn } from 'node:child_process';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import net from 'node:net';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';
import { createStandardCorpora, type CorpusCase } from '../core/corpus-generator.js';
import { writeCorpusCase } from '../core/corpus-writer.js';
import { canonicalJson, sha256Hex } from '../core/hash-utils.js';
import type { BrowserAudit, PublishResult } from '../core/types.js';

const repositoryRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const artifactsRoot = path.join(repositoryRoot, 'artifacts');
const corpusRoot = path.join(artifactsRoot, 'corpus');
const releaseRoot = path.join(artifactsRoot, 'releases');
const screenshotRoot = path.join(artifactsRoot, 'screenshots');
const basePort = Number(process.env.ACCEPTANCE_PORT ?? 43191);
const workspaceTmpRoot = path.join(repositoryRoot, '.tmp');
mkdirSync(workspaceTmpRoot, { recursive: true });
process.env.TMPDIR = workspaceTmpRoot;

interface ChildPublishMeasurement {
  key: string;
  code: number | null;
  wallMs: number;
  coreTotalMs: number;
  maxRssMiB: number;
  stderrTail: string;
}

interface BrowserMemoryMeasurement {
  rendererPeakRssMiB: number;
  allProcessPeakRssMiB: number;
  processCount: number;
}

interface BrowserScenarioReport {
  name: string;
  key: string;
  releaseKey: string;
  url: string;
  initialAudit?: BrowserAudit;
  audit: BrowserAudit;
  bootIdUnchanged: boolean;
  consoleErrors: string[];
  requestFailed: Array<{ url: string; failure?: string }>;
  memory: BrowserMemoryMeasurement;
  screenshot?: string;
  initialScreenshot?: string;
}

interface RepeatCheck {
  key: string;
  firstReleaseKey: string;
  secondReleaseKey: string;
  releaseKeyStable: boolean;
  mappingCountFirst: number;
  mappingCountSecond: number;
  mappingDiffCount: number;
  conclusionsEqual: boolean;
}

interface MappingCheck {
  key: string;
  resourceCount: number;
  mappingCount: number;
  missingMappingCount: number;
  duplicateArtifactNameOwners: number;
  conflictCount: number;
  conflictLimit: number;
  conflictWithinTwoPercent: boolean;
  fieldErrorCount: number;
  generationCount: number;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function round(value: number, digits = 3): number {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

function getFreePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const address = server.address();
      const port = typeof address === 'object' && address ? address.port : basePort;
      server.close(() => resolve(port));
    });
  });
}

function resolveChromeExecutable(): string {
  const configured = process.env.CHROME_BIN;
  if (configured) return configured;
  const candidates = [
    '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
    '/home/liang/.cache/ms-playwright/chromium-1243/chrome-linux64/chrome',
    '/home/liang/.cache/ms-playwright/chromium_headless_shell-1255/chrome-linux/headless_shell',
  ];
  for (const candidate of candidates) {
    try {
      readFileSync(candidate);
      return candidate;
    } catch {
      // Continue to the next browser binary.
    }
  }
  throw new Error('未找到可用 Chromium；请设置 CHROME_BIN');
}

function chromeEnvironment(): NodeJS.ProcessEnv {
  const libraryDirectories = [
    '/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu',
    '/home/liang/.local/chromium-libs/extracted/usr/lib/x86_64-linux-gnu',
    '/home/liang/.local/chrome-libs/root/usr/lib/x86_64-linux-gnu',
  ].filter((directory) => {
    try {
      readFileSync(path.join(directory, 'libnspr4.so'));
      return true;
    } catch {
      return false;
    }
  });
  const ldLibraryPath = [
    ...libraryDirectories,
    process.env.LD_LIBRARY_PATH ?? '',
  ].filter(Boolean).join(':');
  return { ...process.env, LD_LIBRARY_PATH: ldLibraryPath, UV_THREADPOOL_SIZE: '16' };
}

function readVmHwmMiB(pid: number): number {
  try {
    const status = readFileSync(`/proc/${pid}/status`, 'utf8');
    const match = status.match(/^VmHWM:\s+(\d+)\s+kB/m);
    return match ? Number(match[1]) / 1024 : 0;
  } catch {
    return 0;
  }
}

async function waitForHealth(baseUrl: string, timeoutMs = 30_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  let lastError = '';
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${baseUrl}/api/health`);
      if (response.ok) return;
      lastError = `HTTP ${response.status}`;
    } catch (error) {
      lastError = error instanceof Error ? error.message : String(error);
    }
    await sleep(200);
  }
  throw new Error(`编排服务未就绪: ${lastError}`);
}

async function publishViaHttp(baseUrl: string, key: string): Promise<PublishResult> {
  const manifestPath = path.join(corpusRoot, key, 'manifest.json');
  const response = await fetch(`${baseUrl}/api/publish`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ manifestPath }),
  });
  const body = await response.json() as PublishResult & { error?: string };
  if (!response.ok || !body.ok) {
    throw new Error(`发布 ${key} 失败: ${body.error ?? JSON.stringify(body).slice(0, 800)}`);
  }
  return body;
}

function runPublishChild(key: string): Promise<ChildPublishMeasurement> {
  const manifestPath = path.join(corpusRoot, key, 'manifest.json');
  const outputRoot = path.join(artifactsRoot, 'perf-publish', key);
  rmSync(outputRoot, { recursive: true, force: true });
  const started = performance.now();
  const child = spawn(process.execPath, [
    path.join(repositoryRoot, 'dist', 'cli', 'publish.js'),
    '--manifest', manifestPath,
    '--release-root', outputRoot,
    '--json',
  ], { cwd: repositoryRoot, env: { ...process.env, UV_THREADPOOL_SIZE: '16' }, stdio: ['ignore', 'pipe', 'pipe'] });
  let stdout = '';
  let stderr = '';
  let maxRssKb = 0;
  const memorySampler = setInterval(() => {
    if (child.pid) maxRssKb = Math.max(maxRssKb, readVmHwmMiB(child.pid) * 1024);
  }, 10);
  child.stdout.on('data', (chunk: Buffer) => { stdout += chunk.toString(); });
  child.stderr.on('data', (chunk: Buffer) => { stderr += chunk.toString(); });
  return new Promise((resolve, reject) => {
    child.on('error', reject);
    child.on('exit', (code) => {
      clearInterval(memorySampler);
      const wallMs = performance.now() - started;
      let coreTotalMs = 0;
      try {
        const parsed = JSON.parse(stdout) as { results?: Array<{ timingMs?: number }> };
        coreTotalMs = parsed.results?.[0]?.timingMs ?? 0;
      } catch {
        // Keep the raw failure in stderr if JSON is unavailable.
      }
      resolve({
        key,
        code,
        wallMs: round(wallMs, 3),
        coreTotalMs: round(coreTotalMs, 3),
        maxRssMiB: round(maxRssKb / 1024, 1),
        stderrTail: stderr.slice(-1200),
      });
    });
  });
}

async function measureBrowserMemory(browser: import('playwright-core').Browser): Promise<BrowserMemoryMeasurement> {
  const cdp = await browser.newBrowserCDPSession();
  let processes: Array<{ id: number; type: string }> = [];
  try {
    const info = await cdp.send('SystemInfo.getProcessInfo') as { processInfo?: Array<{ id: number; type: string }> };
    processes = info.processInfo ?? [];
  } catch {
    processes = [];
  }
  const rendererPeakKb = Math.max(0, ...processes.filter((process) => process.type === 'renderer').map((process) => readVmHwmMiB(process.id) * 1024));
  const allPeakKb = Math.max(0, ...processes.map((process) => readVmHwmMiB(process.id) * 1024));
  return {
    rendererPeakRssMiB: round(rendererPeakKb / 1024, 1),
    allProcessPeakRssMiB: round(allPeakKb / 1024, 1),
    processCount: processes.length,
  };
}

async function runBrowserScenario(options: {
  name: string;
  key: string;
  releaseKey: string;
  fromGeneration: number;
  targetGeneration: number;
  screenshotName: string;
  initialScreenshotName?: string;
}): Promise<BrowserScenarioReport> {
  const executablePath = resolveChromeExecutable();
  const browser = await chromium.launch({
    headless: true,
    executablePath,
    env: chromeEnvironment(),
    args: [
      '--disable-dev-shm-usage',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
        '--no-proxy-server',
      '--disable-background-timer-throttling',
      '--disable-renderer-backgrounding',
    ],
  });
  const consoleErrors: string[] = [];
  const requestFailed: BrowserScenarioReport['requestFailed'] = [];
  let page: import('playwright-core').Page | undefined;
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
    page = await context.newPage();
    page.on('console', (message) => {
      if (message.type() === 'error') consoleErrors.push(message.text());
    });
    page.on('pageerror', (error) => consoleErrors.push(error.message));
    page.on('requestfailed', (request) => {
      requestFailed.push({ url: request.url(), failure: request.failure()?.errorText });
    });

    const url = `http://127.0.0.1:${serverPort}/?manifest=${encodeURIComponent(options.releaseKey)}&from=${options.fromGeneration}&to=${options.targetGeneration}`;
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30_000 });
    await page.waitForFunction(() => window.__FONT_DEMO_READY__ === true, null, { timeout: 30_000 });
    await page.waitForFunction(
      (from) => window.__FONT_RELEASE_AUDIT__?.initial?.targetGenerationIndex === from,
      options.fromGeneration,
      { timeout: 30_000 },
    );
    const initialAudit = await page.evaluate(() => window.__FONT_RELEASE_AUDIT__?.initial) as BrowserAudit | undefined;
    const bootBefore = await page.evaluate(() => window.__BOOT_ID__);
    await page.evaluate(() => document.fonts.ready);

    if (options.initialScreenshotName) {
      mkdirSync(screenshotRoot, { recursive: true });
      await page.screenshot({ path: path.join(screenshotRoot, options.initialScreenshotName), fullPage: true });
    }

    await page.click('#step-button');
    await page.waitForFunction(
      (target) => {
        const audit = window.__FONT_RELEASE_AUDIT__?.lastStep;
        return audit?.phase === 'step-preload'
          && audit.targetGenerationIndex === target
          && Boolean(audit.settledAt);
      },
      options.targetGeneration,
      { timeout: 60_000 },
    );
    const audit = await page.evaluate(() => window.__FONT_RELEASE_AUDIT__?.lastStep) as BrowserAudit;
    const bootAfter = await page.evaluate(() => window.__BOOT_ID__);
    await sleep(800);
    const memory = await measureBrowserMemory(browser);

    mkdirSync(screenshotRoot, { recursive: true });
    const screenshotPath = path.join(screenshotRoot, options.screenshotName);
    await page.screenshot({ path: screenshotPath, fullPage: true });
    return {
      name: options.name,
      key: options.key,
      releaseKey: options.releaseKey,
      url,
      initialAudit,
      audit,
      bootIdUnchanged: bootBefore === bootAfter && Boolean(bootBefore),
      consoleErrors,
      requestFailed,
      memory,
      screenshot: screenshotPath,
      initialScreenshot: options.initialScreenshotName ? path.join(screenshotRoot, options.initialScreenshotName) : undefined,
    };
  } finally {
    await page?.close().catch(() => {});
    await browser.close().catch(() => {});
  }
}

let serverChild: ReturnType<typeof spawn> | undefined;
let serverPort = basePort;
const serverLogs: string[] = [];
const failures: string[] = [];

function check(name: string, condition: boolean, detail?: unknown): boolean {
  if (!condition) failures.push(`${name}${detail === undefined ? '' : `: ${typeof detail === 'string' ? detail : JSON.stringify(detail)}`}`);
  return condition;
}

async function main(): Promise<void> {
  mkdirSync(artifactsRoot, { recursive: true });
  rmSync(corpusRoot, { recursive: true, force: true });
  mkdirSync(corpusRoot, { recursive: true });
  rmSync(releaseRoot, { recursive: true, force: true });
  mkdirSync(releaseRoot, { recursive: true });
  mkdirSync(screenshotRoot, { recursive: true });

  const cases: CorpusCase[] = createStandardCorpora();
  for (const corpusCase of cases) {
    await writeCorpusCase(corpusCase, corpusRoot);
  }

  serverPort = await getFreePort();
  const serverEntry = path.join(repositoryRoot, 'dist', 'cli', 'serve.js');
  serverChild = spawn(process.execPath, [
    serverEntry,
    '--host', '127.0.0.1',
    '--port', String(serverPort),
    '--release-root', releaseRoot,
    '--web-root', path.join(repositoryRoot, 'web'),
    '--dist-root', path.join(repositoryRoot, 'dist'),
    '--manifest-dir', corpusRoot,
  ], { cwd: repositoryRoot, env: chromeEnvironment(), stdio: ['ignore', 'pipe', 'pipe'] });
  serverChild.stdout?.on('data', (chunk: Buffer) => serverLogs.push(chunk.toString()));
  serverChild.stderr?.on('data', (chunk: Buffer) => serverLogs.push(chunk.toString()));
  await waitForHealth(`http://127.0.0.1:${serverPort}`);

  const published = new Map<string, PublishResult>();
  const publishWallMs = new Map<string, number>();
  let serverPeakRssMiB = 0;
  for (const corpusCase of cases) {
    const started = performance.now();
    const result = await publishViaHttp(`http://127.0.0.1:${serverPort}`, corpusCase.key);
    publishWallMs.set(corpusCase.key, round(performance.now() - started, 3));
    published.set(corpusCase.key, result);
    serverPeakRssMiB = Math.max(serverPeakRssMiB, readVmHwmMiB(serverChild.pid ?? 0));
  }
  await sleep(300);
  serverPeakRssMiB = Math.max(serverPeakRssMiB, readVmHwmMiB(serverChild.pid ?? 0));

  const repeatKeys = ['scale-40-g12', 'scale-400-g12', 'stress-400-g12', 'boundary-empty', 'boundary-single', 'boundary-same-digest'];
  const repeatChecks: RepeatCheck[] = [];
  for (const key of repeatKeys) {
    const first = published.get(key)!;
    const second = await publishViaHttp(`http://127.0.0.1:${serverPort}`, key);
    const firstById = new Map(first.mappings.map((mapping) => [mapping.resourceId, mapping]));
    let mappingDiffCount = 0;
    for (const mapping of second.mappings) {
      const previous = firstById.get(mapping.resourceId);
      if (!previous || canonicalJson(previous) !== canonicalJson(mapping)) mappingDiffCount += 1;
    }
    if (first.mappings.length !== second.mappings.length) {
      mappingDiffCount += Math.abs(first.mappings.length - second.mappings.length);
    }
    const conclusionsEqual = canonicalJson(first.conclusions) === canonicalJson(second.conclusions);
    repeatChecks.push({
      key,
      firstReleaseKey: first.releaseKey,
      secondReleaseKey: second.releaseKey,
      releaseKeyStable: first.releaseKey === second.releaseKey,
      mappingCountFirst: first.mappings.length,
      mappingCountSecond: second.mappings.length,
      mappingDiffCount,
      conclusionsEqual,
    });
    check(`重复发布一致:${key}`, mappingDiffCount === 0 && conclusionsEqual && first.releaseKey === second.releaseKey, repeatChecks[repeatChecks.length - 1]);

    const mappingUrl = `http://127.0.0.1:${serverPort}/releases/${first.releaseKey}/mapping.json`;
    const mappingResponse = await fetch(mappingUrl);
    const mappingBundle = (await mappingResponse.json()) as { mappings: PublishResult['mappings'] };
    check(`映射文件可复现:${key}`, mappingBundle.mappings.length === first.mappings.length);
  }

  const mappingChecks: MappingCheck[] = [];
  let verifiedArtifactCount = 0;
  const artifactHashMismatches: unknown[] = [];
  for (const result of published.values()) {
    for (const mapping of result.mappings) {
      verifiedArtifactCount += 1;
      try {
        const bytes = readFileSync(path.join(result.releaseDir, mapping.artifactPath));
        if (sha256Hex(bytes) !== mapping.digest) {
          artifactHashMismatches.push({ releaseKey: result.releaseKey, resourceId: mapping.resourceId });
        }
      } catch (error) {
        artifactHashMismatches.push({ releaseKey: result.releaseKey, resourceId: mapping.resourceId, error: error instanceof Error ? error.message : String(error) });
      }
    }
  }
  check('全部发布产物逐文件 SHA-256 可核对', artifactHashMismatches.length === 0, artifactHashMismatches.slice(0, 20));
  for (const corpusCase of cases) {
    const result = published.get(corpusCase.key)!;
    const nameOwners = new Map<string, string[]>();
    for (const mapping of result.mappings) {
      const owners = nameOwners.get(mapping.artifactName) ?? [];
      owners.push(mapping.resourceId);
      nameOwners.set(mapping.artifactName, owners);
    }
    const duplicateArtifactNameOwners = [...nameOwners.values()].filter((owners) => owners.length > 1).reduce((sum, owners) => sum + owners.length, 0);
    const mappedIds = new Set(result.mappings.map((mapping) => mapping.resourceId));
    const missingMappingCount = corpusCase.manifest.resources.filter((resource) => !mappedIds.has(resource.id)).length;
    const fieldErrorCount = result.mappings.filter((mapping) =>
      !mapping.artifactName
      || !mapping.digest
      || !mapping.url
      || !mapping.generation?.index
      || mapping.conflictClassification === undefined
      || mapping.digestMatchesDeclared === false,
    ).length;
    const conflictWithinTwoPercent = result.checks.conflictCount <= corpusCase.manifest.resources.length * 0.02 + Number.EPSILON;
    const withinBusinessRange = corpusCase.manifest.resources.length >= 40
      && corpusCase.manifest.resources.length <= 400
      && (corpusCase.manifest.generations?.length ?? result.release.generationCount) >= 2
      && (corpusCase.manifest.generations?.length ?? result.release.generationCount) <= 12;
    mappingChecks.push({
      key: corpusCase.key,
      resourceCount: corpusCase.manifest.resources.length,
      mappingCount: result.mappings.length,
      missingMappingCount,
      duplicateArtifactNameOwners,
      conflictCount: result.conflicts.length,
      conflictLimit: result.checks.conflictLimit,
      conflictWithinTwoPercent,
      fieldErrorCount,
      generationCount: result.release.generationCount,
    });
    check(`映射完整唯一:${corpusCase.key}`, missingMappingCount === 0 && duplicateArtifactNameOwners === 0 && fieldErrorCount === 0, mappingChecks[mappingChecks.length - 1]);
    if (withinBusinessRange) {
      check(`冲突比例≤2%:${corpusCase.key}`, conflictWithinTwoPercent, { conflicts: result.conflicts.length, resources: corpusCase.manifest.resources.length });
    }
  }

  const publishChild40 = await runPublishChild('scale-40-g12');
  const publishChild400 = await runPublishChild('scale-400-g12');
  check('40 资源发布子进程成功', publishChild40.code === 0 && publishChild40.coreTotalMs > 0, publishChild40.stderrTail);
  check('400 资源发布子进程成功', publishChild400.code === 0 && publishChild400.coreTotalMs > 0, publishChild400.stderrTail);

  const key40 = 'scale-40-g12';
  const key400 = 'scale-400-g12';
  const keyStress = 'stress-400-g12';
  const browser40 = await runBrowserScenario({
    name: 'scale-40-g12', key: key40, releaseKey: published.get(key40)!.releaseKey,
    fromGeneration: 11, targetGeneration: 12, screenshotName: 'scale-40-final.png',
  });
  const browser400 = await runBrowserScenario({
    name: 'scale-400-g12', key: key400, releaseKey: published.get(key400)!.releaseKey,
    fromGeneration: 11, targetGeneration: 12, screenshotName: 'scale-400-final.png',
  });
  const browserStress = await runBrowserScenario({
    name: 'stress-400-g12', key: keyStress, releaseKey: published.get(keyStress)!.releaseKey,
    fromGeneration: 11, targetGeneration: 12, screenshotName: 'stress-400-final.png', initialScreenshotName: 'stress-400-initial.png',
  });

  for (const scenario of [browser40, browser400, browserStress]) {
    check(`浏览器审计通过:${scenario.name}`, scenario.audit.ok, {
      errors: scenario.audit.errors,
      mixed: scenario.audit.mixedGenerationEntries,
      stale: scenario.audit.staleReferences,
      mismatches: scenario.audit.mismatches,
      hidden: scenario.audit.hiddenActiveCards,
      consoleErrors: scenario.consoleErrors,
      requestFailed: scenario.requestFailed,
    });
    check(`无整页重载:${scenario.name}`, scenario.bootIdUnchanged);
    check(`无控制台错误/失败请求:${scenario.name}`, scenario.consoleErrors.length === 0 && scenario.requestFailed.length === 0, {
      consoleErrors: scenario.consoleErrors.slice(0, 10), requestFailed: scenario.requestFailed,
    });
    check(`页面进程内存≤384MiB:${scenario.name}`, scenario.memory.rendererPeakRssMiB <= 384, scenario.memory);
  }

  const stressResult = published.get(keyStress)!;
  const stressAudit = browserStress.audit;
  const expectedStressActive = stressResult.mappings.filter((mapping) => mapping.generation.index === 12 && mapping.status === 'mapped');
  const stressAuditById = new Map(stressAudit.activeResources.map((resource) => [resource.resourceId, resource]));
  const stressItemMismatches: unknown[] = [];
  if (stressAudit.activeCount !== expectedStressActive.length) {
    stressItemMismatches.push({ field: 'activeCount', expected: expectedStressActive.length, actual: stressAudit.activeCount });
  }
  for (const mapping of expectedStressActive) {
    const active = stressAuditById.get(mapping.resourceId);
    if (!active) {
      stressItemMismatches.push({ resourceId: mapping.resourceId, field: 'present', expected: true, actual: false });
      continue;
    }
    if (active.generationIndex !== mapping.generation.index) stressItemMismatches.push({ resourceId: mapping.resourceId, field: 'generation', expected: mapping.generation.index, actual: active.generationIndex });
    if (active.url !== mapping.url) stressItemMismatches.push({ resourceId: mapping.resourceId, field: 'url', expected: mapping.url, actual: active.url });
    if (active.digest !== mapping.digest) stressItemMismatches.push({ resourceId: mapping.resourceId, field: 'digest', expected: mapping.digest, actual: active.digest });
    if (active.artifactName !== mapping.artifactName) stressItemMismatches.push({ resourceId: mapping.resourceId, field: 'artifactName', expected: mapping.artifactName, actual: active.artifactName });
  }
  for (const active of stressAudit.activeResources) {
    if (!expectedStressActive.some((mapping) => mapping.resourceId === active.resourceId)) {
      stressItemMismatches.push({ resourceId: active.resourceId, field: 'unexpected-active', actual: active });
    }
  }
  check('400/12 逐项资源错配为零', stressItemMismatches.length === 0, stressItemMismatches.slice(0, 20));

  for (const kind of ['glyph-volume', 'coverage-list'] as const) {
    const expectedKind = expectedStressActive.filter((mapping) => mapping.kind === kind);
    const actualConclusion = stressAudit.generationsByType[kind];
    check(`按类型核对在用代:${kind}`,
      actualConclusion?.generationIndex === 12 && actualConclusion.resourceCount === expectedKind.length,
      { expected: { generation: 12, count: expectedKind.length }, actual: actualConclusion });
  }
  const badStepRequests = stressAudit.requests.filter((record) =>
    record.phase === 'step-preload' && (record.generationIndex !== 12 || !record.url.includes('/artifacts/gen-12/')));
  check('步进请求全部属于第12代产物', badStepRequests.length === 0, badStepRequests);
  check('待裁定依赖完整资源数为零', stressResult.pendingAdjudication.every((mapping) => !mapping.dependencyComplete)
    && stressResult.checks.pendingWithCompleteDependencies === 0,
    stressResult.pendingAdjudication.map((mapping) => ({ id: mapping.resourceId, dependencyComplete: mapping.dependencyComplete })));
  check('压力清单冲突数恰好≤8且未拒绝发布', stressResult.checks.conflictCount === 8 && stressResult.ok);

  const publishRatioServer = published.get(key400)!.timing.totalMs / Math.max(published.get(key40)!.timing.totalMs, 1e-6);
  const publishRatioChild = publishChild400.coreTotalMs / Math.max(publishChild40.coreTotalMs, 1e-6);
  const browserRatio = browser400.audit.durationMs! / Math.max(browser40.audit.durationMs ?? 1e-6, 1e-6);
  const publishMemoryRatio = publishChild400.maxRssMiB / Math.max(publishChild40.maxRssMiB, 0.1);
  const pageMemoryRatio = browser400.memory.rendererPeakRssMiB / Math.max(browser40.memory.rendererPeakRssMiB, 0.1);

  check('发布耗时比≤2.5x（服务端编排）', publishRatioServer <= 2.5, { ratio: round(publishRatioServer), t40: published.get(key40)!.timing.totalMs, t400: published.get(key400)!.timing.totalMs });
  check('发布耗时比≤2.5x（CLI 内核）', publishRatioChild <= 2.5, { ratio: round(publishRatioChild), ...publishChild40, ...publishChild400 });
  check('浏览器步进耗时比≤2.5x', browserRatio <= 2.5, { ratio: round(browserRatio), t40: browser40.audit.durationMs, t400: browser400.audit.durationMs });
  check('编排服务峰值内存≤384MiB', serverPeakRssMiB <= 384, { serverPeakRssMiB: round(serverPeakRssMiB) });
  check('400 发布子进程峰值内存≤384MiB', publishChild400.maxRssMiB <= 384, publishChild400);
  check('发布进程内存增幅≤2x', publishMemoryRatio <= 2, { ratio: round(publishMemoryRatio), m40: publishChild40.maxRssMiB, m400: publishChild400.maxRssMiB });
  check('400 页面渲染进程峰值内存≤384MiB', browser400.memory.rendererPeakRssMiB <= 384, browser400.memory);
  check('页面进程内存增幅≤2x', pageMemoryRatio <= 2, { ratio: round(pageMemoryRatio), m40: browser40.memory.rendererPeakRssMiB, m400: browser400.memory.rendererPeakRssMiB });

  let chromeVersion = '';
  try {
    chromeVersion = execFileSync(resolveChromeExecutable(), ['--version'], { env: chromeEnvironment(), encoding: 'utf8', timeout: 5000 }).trim();
  } catch {
    chromeVersion = 'unknown';
  }

  const report = {
    schemaVersion: 1,
    generatedAt: new Date().toISOString(),
    ok: failures.length === 0,
    environment: {
      node: process.version,
      platform: process.platform,
      arch: process.arch,
      chromeExecutable: resolveChromeExecutable(),
      chromeVersion,
      port: serverPort,
    },
    thresholds: {
      timeRatioMax: 2.5,
      memoryMiBMax: 384,
      memoryGrowthRatioMax: 2,
      conflictRatioMax: 0.02,
    },
    corpora: cases.map((corpusCase) => ({
      key: corpusCase.key,
      resources: corpusCase.manifest.resources.length,
      generations: corpusCase.manifest.generations?.length ?? 0,
      files: corpusCase.files.length,
      manifestPath: path.join(corpusRoot, corpusCase.directoryName, 'manifest.json'),
    })),
    mappingChecks,
    artifactVerification: {
      checkedArtifactCount: verifiedArtifactCount,
      mismatchCount: artifactHashMismatches.length,
      mismatches: artifactHashMismatches.slice(0, 50),
    },
    repeatChecks,
    publish: {
      server: {
        key40: { timing: published.get(key40)!.timing, httpWallMs: publishWallMs.get(key40), releaseKey: published.get(key40)!.releaseKey },
        key400: { timing: published.get(key400)!.timing, httpWallMs: publishWallMs.get(key400), releaseKey: published.get(key400)!.releaseKey },
        stress: { timing: published.get(keyStress)!.timing, releaseKey: published.get(keyStress)!.releaseKey, checks: published.get(keyStress)!.checks },
        serverPeakRssMiB: round(serverPeakRssMiB),
      },
      childProcess: { scale40: publishChild40, scale400: publishChild400, memoryRatio: round(publishMemoryRatio), timingRatio: round(publishRatioChild) },
      serverTimingRatio: round(publishRatioServer),
    },
    browser: {
      timingRatio: round(browserRatio),
      pageMemoryRatio: round(pageMemoryRatio),
      scenarios: [browser40, browser400, browserStress],
    },
    stressVerification: {
      releaseKey: stressResult.releaseKey,
      expectedActiveCount: expectedStressActive.length,
      actualActiveCount: stressAudit.activeCount,
      itemMismatchCount: stressItemMismatches.length,
      itemMismatches: stressItemMismatches,
      glyphConclusion: stressAudit.generationsByType['glyph-volume'],
      coverageConclusion: stressAudit.generationsByType['coverage-list'],
      pending: stressResult.pendingAdjudication.map((mapping) => ({
        resourceId: mapping.resourceId,
        generationIndex: mapping.generation.index,
        dependencyComplete: mapping.dependencyComplete,
        classification: mapping.conflictClassification,
        reasons: mapping.conflictReasons,
      })),
    },
    checks: {
      mappingUniqueAllCases: mappingChecks.every((check) => check.duplicateArtifactNameOwners === 0 && check.missingMappingCount === 0 && check.fieldErrorCount === 0),
      artifactHashesVerified: artifactHashMismatches.length === 0,
      conflictCapAllBusinessCases: mappingChecks.filter((check) => check.resourceCount >= 40).every((check) => check.conflictWithinTwoPercent),
      repeatZeroDiff: repeatChecks.every((check) => check.mappingDiffCount === 0 && check.conclusionsEqual && check.releaseKeyStable),
      browserWholeGenerationConvergence: [browser40, browser400, browserStress].every((scenario) => scenario.audit.ok && scenario.bootIdUnchanged),
      stressItemZeroMismatch: stressItemMismatches.length === 0,
      timingRatios: publishRatioServer <= 2.5 && publishRatioChild <= 2.5 && browserRatio <= 2.5,
      memoryLimits: serverPeakRssMiB <= 384
        && publishChild400.maxRssMiB <= 384
        && publishMemoryRatio <= 2
        && browser400.memory.rendererPeakRssMiB <= 384
        && pageMemoryRatio <= 2,
    },
    failures,
    serverLogTail: serverLogs.join('\n').slice(-6000),
  };

  writeFileSync(path.join(artifactsRoot, 'acceptance-report.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
  writeFileSync(path.join(artifactsRoot, 'result.json'), `${JSON.stringify({
    ok: report.ok,
    reportPath: path.join(artifactsRoot, 'acceptance-report.json'),
    checks: report.checks,
    metrics: {
      publishServerRatio: report.publish.serverTimingRatio,
      publishCliRatio: report.publish.childProcess.timingRatio,
      browserRatio: report.browser.timingRatio,
      serverPeakRssMiB: report.publish.server.serverPeakRssMiB,
      publish400RssMiB: publishChild400.maxRssMiB,
      browser400RendererRssMiB: browser400.memory.rendererPeakRssMiB,
      pageMemoryRatio: report.browser.pageMemoryRatio,
    },
    failures,
  }, null, 2)}\n`, 'utf8');
  writeAcceptanceSummary(report, path.join(artifactsRoot, 'acceptance-summary.md'));

  console.log(`\n[acceptance] report: ${path.join(artifactsRoot, 'acceptance-report.json')}`);
  console.log(`[acceptance] ok=${report.ok} failures=${failures.length}`);
  console.log(`[acceptance] ratios publishServer=${round(publishRatioServer)} publishCli=${round(publishRatioChild)} browser=${round(browserRatio)}`);
  console.log(`[acceptance] RSS server=${round(serverPeakRssMiB)}MiB publish400=${publishChild400.maxRssMiB}MiB page400=${browser400.memory.rendererPeakRssMiB}MiB`);
  if (failures.length > 0) {
    console.error(failures.slice(0, 30).map((failure) => `- ${failure}`).join('\n'));
    process.exitCode = 1;
  }
}

function writeAcceptanceSummary(report: Record<string, unknown>, outputPath: string): void {
  const data = report as unknown as {
    ok: boolean;
    generatedAt: string;
    environment: { chromeVersion: string };
    mappingChecks: MappingCheck[];
    repeatChecks: RepeatCheck[];
    publish: { serverTimingRatio: number; childProcess: { timingRatio: number; memoryRatio: number; scale40: ChildPublishMeasurement; scale400: ChildPublishMeasurement }; server: { serverPeakRssMiB: number } };
    browser: { timingRatio: number; pageMemoryRatio: number; scenarios: BrowserScenarioReport[] };
    stressVerification: { glyphConclusion?: { generationIndex: number; resourceCount: number }; coverageConclusion?: { generationIndex: number; resourceCount: number }; itemMismatchCount: number; expectedActiveCount: number; actualActiveCount: number };
    checks: Record<string, boolean>;
    failures: string[];
  };
  const lines: string[] = [];
  lines.push('# 字库资源版本编排验收报告');
  lines.push('');
  lines.push(`- 生成时间：${data.generatedAt}`);
  lines.push(`- 总体结论：${data.ok ? '通过' : '未通过'}`);
  lines.push(`- Chromium：${data.environment.chromeVersion}`);
  lines.push('');
  lines.push('## 映射与重复发布');
  lines.push('');
  lines.push('| 清单 | 资源 | 代 | 映射 | 重名占用 | 冲突 | 2%上限 | 字段错误 |');
  lines.push('| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |');
  for (const check of data.mappingChecks) {
    lines.push(`| ${check.key} | ${check.resourceCount} | ${check.generationCount} | ${check.mappingCount} | ${check.duplicateArtifactNameOwners} | ${check.conflictCount} | ${check.conflictWithinTwoPercent ? '是' : '否'} | ${check.fieldErrorCount} |`);
  }
  lines.push('');
  lines.push('| 重复清单 | 映射差异 | 结论一致 | ReleaseKey 稳定 |');
  lines.push('| --- | ---: | --- | --- |');
  for (const check of data.repeatChecks) {
    lines.push(`| ${check.key} | ${check.mappingDiffCount} | ${check.conclusionsEqual ? '是' : '否'} | ${check.releaseKeyStable ? '是' : '否'} |`);
  }
  lines.push('');
  lines.push('## 性能与内存');
  lines.push('');
  lines.push(`- 发布耗时比（服务端 totalMs，400/40）：${data.publish.serverTimingRatio}（上限 2.5）`);
  lines.push(`- 发布耗时比（CLI 编排内核，400/40）：${data.publish.childProcess.timingRatio}（上限 2.5）`);
  lines.push(`- 浏览器步进耗时比（400/40）：${data.browser.timingRatio}（上限 2.5）`);
  lines.push(`- 编排服务峰值 RSS：${data.publish.server.serverPeakRssMiB} MiB（上限 384）`);
  lines.push(`- CLI 发布进程峰值 RSS：40=${data.publish.childProcess.scale40.maxRssMiB} MiB，400=${data.publish.childProcess.scale400.maxRssMiB} MiB，增幅比=${data.publish.childProcess.memoryRatio}`);
  lines.push(`- 页面渲染进程峰值 RSS：40=${data.browser.scenarios[0]?.memory.rendererPeakRssMiB} MiB，400=${data.browser.scenarios[1]?.memory.rendererPeakRssMiB} MiB，增幅比=${data.browser.pageMemoryRatio}`);
  lines.push('');
  lines.push('## 400 资源 / 12 代跨代核对');
  lines.push('');
  lines.push(`- 期望在用 mapped 资源：${data.stressVerification.expectedActiveCount}；浏览器实际：${data.stressVerification.actualActiveCount}`);
  lines.push(`- 逐项错配：${data.stressVerification.itemMismatchCount}`);
  lines.push(`- 字形卷在用代：G${data.stressVerification.glyphConclusion?.generationIndex ?? '—'}，${data.stressVerification.glyphConclusion?.resourceCount ?? 0} 项`);
  lines.push(`- 码点覆盖清单在用代：G${data.stressVerification.coverageConclusion?.generationIndex ?? '—'}，${data.stressVerification.coverageConclusion?.resourceCount ?? 0} 项`);
  for (const scenario of data.browser.scenarios) {
    lines.push(`- ${scenario.name}：audit.ok=${scenario.audit.ok}，混代=${scenario.audit.mixedGenerationEntries.length}，陈旧=${scenario.audit.staleReferences.length}，错配=${scenario.audit.mismatches.length}，耗时=${scenario.audit.durationMs} ms，载入=${scenario.audit.loadedBytes} B，渲染峰值=${scenario.memory.rendererPeakRssMiB} MiB`);
  }
  lines.push('');
  lines.push('## 自动检查');
  lines.push('');
  for (const [name, passed] of Object.entries(data.checks)) {
    lines.push(`- ${passed ? '✅' : '❌'} ${name}`);
  }
  if (data.failures.length > 0) {
    lines.push('');
    lines.push('## 失败项');
    for (const failure of data.failures) lines.push(`- ${failure}`);
  }
  writeFileSync(outputPath, `${lines.join('\n')}\n`, 'utf8');
}

main().catch((error) => {
  failures.push(error instanceof Error ? error.stack ?? error.message : String(error));
  console.error(error);
  try {
    writeFileSync(path.join(artifactsRoot, 'acceptance-report.json'), `${JSON.stringify({
      schemaVersion: 1,
      ok: false,
      generatedAt: new Date().toISOString(),
      failures,
      serverLogTail: serverLogs.join('\n').slice(-6000),
    }, null, 2)}\n`, 'utf8');
  } catch {
    // Report writing is best effort during a fatal startup failure.
  }
  process.exitCode = 1;
}).finally(() => {
  if (serverChild && !serverChild.killed) serverChild.kill('SIGTERM');
  setTimeout(() => process.exit(process.exitCode ?? 0), 300);
});
