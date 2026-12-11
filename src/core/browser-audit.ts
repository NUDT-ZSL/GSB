import { chromium, type Browser, type Page } from 'playwright-core';
import { existsSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { projectRoot } from './io.js';
import { compareSpecificity, selectorSpecificity, valuesEquivalent } from './computed-compare.js';
import { percentileMs } from './adjudicate.js';
import type { AdjudicationResult } from './types.js';

const LOCAL_TMP_DIR = resolve(projectRoot(), '.tmp');
mkdirSync(LOCAL_TMP_DIR, { recursive: true });
if (!process.env.TMPDIR || process.env.TMPDIR === '/tmp') {
  process.env.TMPDIR = LOCAL_TMP_DIR;
}

export function chromiumExecutablePath(): string | undefined {
  const candidates = [
    process.env.PLAYWRIGHT_CHROMIUM_PATH,
    '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
  ].filter((value): value is string => Boolean(value));
  return candidates.find((candidate) => existsSync(candidate));
}

export function browserEnv(): NodeJS.ProcessEnv {
  const env = { ...process.env };
  const libDir = '/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu';
  if (existsSync(resolve(libDir, 'libnss3.so'))) {
    env.LD_LIBRARY_PATH = `${libDir}${env.LD_LIBRARY_PATH ? `:${env.LD_LIBRARY_PATH}` : ''}`;
  }
  if (existsSync('/home/liang/.local/share/fonts')) env.XDG_DATA_HOME = '/home/liang/.local/share';
  return env;
}

export async function launchAuditBrowser(): Promise<Browser> {
  const executablePath = chromiumExecutablePath();
  if (!executablePath) throw new Error('未找到可用的 Chromium 可执行文件');
  return chromium.launch({
    headless: true,
    executablePath,
    env: browserEnv(),
    args: [
      '--no-sandbox',
      '--disable-dev-shm-usage',
      '--disable-gpu',
      '--disable-extensions',
      '--disable-background-networking',
      '--disable-sync',
      '--mute-audio',
      '--force-device-scale-factor=1',
    ],
  });
}

interface ExtractedTarget {
  ruleIndex: number;
  selector: string;
  found: boolean;
  matches?: number[];
  computed?: Record<string, string>;
  signature?: string;
}

interface ExtractedPage {
  targets: ExtractedTarget[];
  labels: ExtractedTarget[];
  labelCount: number;
}

interface CollectedStyle {
  matches: number[];
  computed: Record<string, string>;
  signature: string;
}

function extractStylesInPage(arg: { selectors: string[]; longhands: string[] }): ExtractedPage {
  const { selectors, longhands } = arg;
  const collect = (el: Element): CollectedStyle => {
    const computedStyle = getComputedStyle(el);
    const computed: Record<string, string> = {};
    for (const longhand of longhands) {
      try {
        computed[longhand] = computedStyle.getPropertyValue(longhand) || '';
      } catch {
        computed[longhand] = '';
      }
    }
    computed['font-size'] = computedStyle.getPropertyValue('font-size') || '';
    const matches: number[] = [];
    selectors.forEach((selector, index) => {
      try {
        if (el.matches(selector)) matches.push(index);
      } catch {
        // 受限选择器语法均有效
      }
    });
    const className = el.className as unknown;
    const signature = typeof className === 'string'
      ? className
      : (className as { baseVal?: string })?.baseVal ?? '';
    return { matches, computed, signature };
  };
  const targets: ExtractedTarget[] = selectors.map((selector, index) => {
    let element: Element | null = document.querySelector(`[data-probe-rule="${index}"]`);
    if (!element) {
      if (selector === ':root' || selector === 'html') element = document.documentElement;
      else {
        try {
          element = document.querySelector(selector);
        } catch {
          element = null;
        }
      }
    }
    if (!element) return { ruleIndex: index, selector, found: false };
    return { ruleIndex: index, selector, found: true, ...collect(element) };
  });
  const signatures = new Map<string, Element>();
  document.querySelectorAll('#map .map-label').forEach((element) => {
    const signature = typeof element.className === 'string' ? element.className : '';
    if (!signatures.has(signature)) signatures.set(signature, element);
  });
  const labels: ExtractedTarget[] = [...signatures.values()].slice(0, 80).map((element) => ({
    ruleIndex: -1,
    selector: '.map-label',
    found: true,
    ...collect(element),
  }));
  return {
    targets,
    labels,
    labelCount: document.querySelectorAll('#map .map-label').length,
  };
}

export interface ConsistencyMismatch {
  target: string;
  declarationId: string;
  longhand: string;
  expected: string;
  computed: string;
  reason: string;
}

export interface ConsistencyAuditResult {
  sheetId: string;
  probeTargetsFound: number;
  realLabelSignatures: number;
  realLabelCount: number;
  checkedBindings: number;
  matchedBindings: number;
  bindingConsistency: number;
  effectiveDeclarationsChecked: number;
  consistentDeclarations: number;
  declarationConsistency: number;
  customPropertyChecks: number;
  customPropertyMatches: number;
  mismatches: ConsistencyMismatch[];
  pageErrors: string[];
  consoleErrors: string[];
}

export async function runConsistencyAudit(
  baseUrl: string,
  sheetId: 'base' | 'release',
  result: AdjudicationResult,
): Promise<ConsistencyAuditResult> {
  const browser = await launchAuditBrowser();
  const pageErrors: string[] = [];
  const consoleErrors: string[] = [];
  try {
    const context = await browser.newContext({ viewport: { width: 1366, height: 768 }, deviceScaleFactor: 1 });
    const page = await context.newPage();
    page.on('pageerror', (error) => pageErrors.push(error.message));
    page.on('console', (message) => {
      if (message.type() === 'error') consoleErrors.push(message.text());
    });
    await page.goto(`${baseUrl}/preview.html?sheet=${sheetId}&density=dense&probe=1`, { waitUntil: 'load', timeout: 30000 });
    await page.waitForFunction('window.__previewReady === true || window.__previewError', { timeout: 20000 });
    const previewError = await page.evaluate('window.__previewError ?? null');
    if (previewError) throw new Error(`预览页构建失败：${previewError}`);

    const selectors = await page.evaluate<string[]>('window.__sheetSelectors');
    const customNames = result.cascadeBindings.map((binding) => binding.longhand).filter((name) => name.startsWith('--'));
    const renderedLonghands = [...new Set(result.cascadeBindings.map((binding) => binding.longhand).filter((name) => !name.startsWith('--')))];
    const extracted = await page.evaluate(extractStylesInPage, { selectors, longhands: renderedLonghands });
    const customExtracted = customNames.length > 0
      ? await page.evaluate(extractStylesInPage, { selectors, longhands: customNames })
      : null;

    const bindingsByRule = new Map<number, AdjudicationResult['cascadeBindings']>();
    for (const binding of result.cascadeBindings) {
      const list = bindingsByRule.get(binding.ruleIndex) ?? [];
      list.push(binding);
      bindingsByRule.set(binding.ruleIndex, list);
    }

    let checkedBindings = 0;
    let matchedBindings = 0;
    const mismatches: ConsistencyMismatch[] = [];
    const declarationObservations = new Map<string, { total: number; ok: number }>();

    const evaluateTargets = (targets: ExtractedTarget[], targetLabel: string, collected: ExtractedPage | null) => {
      for (const target of targets) {
        if (!target.found || !target.matches || !target.computed) continue;
        const winners = new Map<string, { declarationId: string; value: string; ruleIndex: number }>();
        const specificityByLonghand = new Map<string, [number, number, number]>();
        for (const ruleIndex of target.matches) {
          const spec = selectorSpecificity(selectors[ruleIndex] ?? '');
          for (const binding of bindingsByRule.get(ruleIndex) ?? []) {
            const existingSpec = specificityByLonghand.get(binding.longhand);
            const current = winners.get(binding.longhand);
            if (!current || !existingSpec || compareSpecificity(spec, existingSpec) > 0
              || (compareSpecificity(spec, existingSpec) === 0 && ruleIndex > current.ruleIndex)) {
              winners.set(binding.longhand, { declarationId: binding.declarationId, value: binding.value, ruleIndex });
              specificityByLonghand.set(binding.longhand, spec);
            }
          }
        }
        const fontSizePx = Number.parseFloat(target.computed['font-size'] ?? '16px') || 16;
        for (const [longhand, winner] of winners) {
          const computedRaw = target.computed[longhand];
          if (computedRaw === undefined) continue;
          checkedBindings += 1;
          const observation = declarationObservations.get(winner.declarationId) ?? { total: 0, ok: 0 };
          observation.total += 1;
          const comparison = valuesEquivalent(longhand, winner.value, computedRaw, fontSizePx);
          if (comparison.ok) {
            matchedBindings += 1;
            observation.ok += 1;
          } else {
            mismatches.push({
              target: `${targetLabel}:${target.selector}${target.signature ? ` [${target.signature}]` : ''}`,
              declarationId: winner.declarationId,
              longhand,
              expected: winner.value,
              computed: computedRaw,
              reason: comparison.reason ?? '不一致',
            });
          }
          declarationObservations.set(winner.declarationId, observation);
        }
      }
    };

    evaluateTargets(extracted.targets, 'probe', extracted);
    evaluateTargets(extracted.labels, 'label', extracted);

    let customPropertyChecks = 0;
    let customPropertyMatches = 0;
    if (customExtracted) {
      for (const target of customExtracted.targets) {
        if (!target.found || !target.computed) continue;
        for (const name of customNames) {
          const binding = result.cascadeBindings.find((item) => item.longhand === name && item.ruleIndex === target.ruleIndex);
          if (!binding) continue;
          customPropertyChecks += 1;
          const norm = (value: string) => value.replace(/\s*,\s*/g, ',').replace(/\s+/g, ' ').trim().toLowerCase();
          if (norm(target.computed[name] ?? '') === norm(binding.value)) customPropertyMatches += 1;
          else mismatches.push({
            target: `custom:${target.selector}`, declarationId: binding.declarationId, longhand: name,
            expected: binding.value, computed: target.computed[name] ?? '', reason: '自定义属性计算值不一致',
          });
        }
      }
    }

    const declarationEntries = [...declarationObservations.entries()];
    const consistentDeclarations = declarationEntries.filter(([, observation]) => observation.ok === observation.total).length;

    await context.close();
    return {
      sheetId,
      probeTargetsFound: extracted.targets.filter((target) => target.found).length,
      realLabelSignatures: extracted.labels.length,
      realLabelCount: extracted.labelCount,
      checkedBindings,
      matchedBindings,
      bindingConsistency: checkedBindings === 0 ? 0 : matchedBindings / checkedBindings,
      effectiveDeclarationsChecked: declarationEntries.length,
      consistentDeclarations,
      declarationConsistency: declarationEntries.length === 0 ? 0 : consistentDeclarations / declarationEntries.length,
      customPropertyChecks,
      customPropertyMatches,
      mismatches: mismatches.slice(0, 100),
      pageErrors,
      consoleErrors,
    };
  } finally {
    await browser.close();
  }
}

export interface PaintSample {
  run: number;
  ms: number;
  labelCount: number;
}

export interface PaintAuditResult {
  sheetId: string;
  density: string;
  samples: number;
  throttleRate: number;
  viewport: string;
  p50Ms: number;
  p95Ms: number;
  p99Ms: number;
  maxMs: number;
  meanMs: number;
  values: number[];
}

export async function runPaintAudit(
  baseUrl: string,
  sheetId: 'base' | 'release',
  density: 'sparse' | 'dense',
  sampleCount = 21,
  throttleRate = 4,
): Promise<PaintAuditResult> {
  const browser = await launchAuditBrowser();
  try {
    const context = await browser.newContext({ viewport: { width: 1366, height: 768 }, deviceScaleFactor: 1 });
    const page = await context.newPage();
    const cdp = await context.newCDPSession(page);
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: throttleRate });
    const samples: PaintSample[] = [];
    for (let run = 0; run < sampleCount; run += 1) {
      await page.goto(
        `${baseUrl}/preview.html?sheet=${sheetId}&density=${density}&measure=1&run=${run}`,
        { waitUntil: 'load', timeout: 30000 },
      );
      await page.waitForFunction('window.__previewReady === true || window.__previewError', { timeout: 20000 });
      const previewError = await page.evaluate('window.__previewError ?? null');
      if (previewError) throw new Error(`绘制探针页失败：${previewError}`);
      const ms = await page.evaluate<number>('window.__renderCompleteMs');
      const labelCount = await page.evaluate<number>('window.__labelCount');
      samples.push({ run, ms: Number(ms.toFixed(2)), labelCount });
    }
    const values = samples.map((sample) => sample.ms).sort((a, b) => a - b);
    const mean = values.reduce((sum, value) => sum + value, 0) / values.length;
    return {
      sheetId,
      density,
      samples: sampleCount,
      throttleRate,
      viewport: '1366x768@1x',
      p50Ms: Number(percentileMs(values, 50).toFixed(2)),
      p95Ms: Number(percentileMs(values, 95).toFixed(2)),
      p99Ms: Number(percentileMs(values, 99).toFixed(2)),
      maxMs: Number(Math.max(...values).toFixed(2)),
      meanMs: Number(mean.toFixed(2)),
      values: samples.map((sample) => sample.ms),
    };
  } finally {
    await browser.close();
  }
}

export interface ConsoleUiAuditResult {
  rowCountOnLoad: number;
  baseVerdict: string;
  reasonFilterRows: number;
  reasonFilterCode: string;
  drawerOpened: boolean;
  releaseVerdict: string;
  screenshots: string[];
  pageErrors: string[];
  consoleErrors: string[];
}

export async function runConsoleUiAudit(
  baseUrl: string,
  reasonCountByCode: Record<string, number>,
  screenshotDir: string,
): Promise<ConsoleUiAuditResult> {
  mkdirSync(screenshotDir, { recursive: true });
  const browser = await launchAuditBrowser();
  const pageErrors: string[] = [];
  const consoleErrors: string[] = [];
  const screenshots: string[] = [];
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
    const page: Page = await context.newPage();
    page.on('pageerror', (error) => pageErrors.push(error.message));
    page.on('console', (message) => {
      if (message.type() === 'error') consoleErrors.push(message.text());
    });
    await page.goto(`${baseUrl}/index.html`, { waitUntil: 'load', timeout: 30000 });
    await page.waitForFunction('document.querySelectorAll("#rows tr[data-id]").length === 1200', { timeout: 20000 });
    const rowCountOnLoad = await page.locator('#rows tr[data-id]').count();
    const baseVerdict = await page.getAttribute('#verdict-card', 'data-verdict');

    const reasonCode = 'unit-out-of-range';
    await page.click(`.chip[data-reason="${reasonCode}"]`);
    const expectedReasonRows = reasonCountByCode[reasonCode] ?? 0;
    await page.waitForFunction(
      `document.querySelectorAll('#rows tr[data-reason="${reasonCode}"]').length === ${expectedReasonRows}`,
      { timeout: 10000 },
    );
    const reasonFilterRows = await page.locator(`#rows tr[data-reason="${reasonCode}"]`).count();

    await page.click('#rows tr[data-id]');
    await page.waitForSelector('#drawer-body .detail-section', { timeout: 10000 });
    const drawerOpened = await page.locator('#drawer:not(.hidden)').count() === 1;
    const drawerPath = resolve(screenshotDir, 'console-drawer.png');
    await page.screenshot({ path: drawerPath });
    screenshots.push(drawerPath);
    await page.click('#drawer-close');

    await page.selectOption('#batch-select', 'release');
    await page.waitForFunction("document.getElementById('verdict-card').dataset.verdict === 'releasable'", { timeout: 20000 });
    const releaseVerdict = await page.getAttribute('#verdict-card', 'data-verdict');
    const releasePath = resolve(screenshotDir, 'console-release.png');
    await page.screenshot({ path: releasePath, fullPage: false });
    screenshots.push(releasePath);

    await page.selectOption('#batch-select', 'base');
    await page.waitForFunction("document.getElementById('verdict-card').dataset.verdict === 'needs-revision'", { timeout: 20000 });
    await page.evaluate('window.scrollTo(0, 0)');
    const basePath = resolve(screenshotDir, 'console-base.png');
    await page.screenshot({ path: basePath, fullPage: false });
    screenshots.push(basePath);

    return { rowCountOnLoad, baseVerdict: baseVerdict ?? '', reasonFilterRows, reasonFilterCode: reasonCode, drawerOpened, releaseVerdict: releaseVerdict ?? '', screenshots, pageErrors, consoleErrors };
  } finally {
    await browser.close();
  }
}

export async function capturePreviewScreenshots(baseUrl: string, screenshotDir: string): Promise<string[]> {
  mkdirSync(screenshotDir, { recursive: true });
  const browser = await launchAuditBrowser();
  const paths: string[] = [];
  try {
    const context = await browser.newContext({ viewport: { width: 1366, height: 768 }, deviceScaleFactor: 1 });
    const page = await context.newPage();
    for (const [name, sheet, density] of [
      ['preview-dense', 'release', 'dense'],
      ['preview-sparse', 'release', 'sparse'],
      ['preview-base-dense', 'base', 'dense'],
    ] as const) {
      await page.goto(`${baseUrl}/preview.html?sheet=${sheet}&density=${density}`, { waitUntil: 'load' });
      await page.waitForFunction('window.__previewReady === true || window.__previewError', { timeout: 20000 });
      await page.waitForTimeout(300);
      const path = resolve(screenshotDir, `${name}.png`);
      await page.screenshot({ path });
      paths.push(path);
    }
    return paths;
  } finally {
    await browser.close();
  }
}

export function artifactPath(...parts: string[]): string {
  return resolve(projectRoot(), 'artifacts', ...parts);
}
