import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';
import { chromium } from 'playwright';
import type { Browser } from 'playwright';
import type { FragmentReference } from './types.js';

const here = dirname(fileURLToPath(import.meta.url));
const projectRoot = resolve(here, '../..');

export interface BrowserTextRecord {
  text: string;
  rowIndex: number;
  rowSegment: string;
  cellOrdinal: number;
  cellPath: string;
  gridRow: number;
  gridCol: number;
  role: string;
  rowspan: number;
  colspan: number;
}

export interface BrowserLinkRecord extends BrowserTextRecord {
  linkText: string;
  href: string;
}

export interface BrowserFragmentRecord {
  fragmentId: string;
  textItems: BrowserTextRecord[];
  links: BrowserLinkRecord[];
}

export interface BrowserAuditResult {
  records: BrowserFragmentRecord[];
  consoleErrors: string[];
  pageErrors: string[];
}

export function browserEnv(): NodeJS.ProcessEnv {
  const env = { ...process.env };
  const candidates = [
    '/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu',
    resolve(projectRoot, 'runtime/chromium-libs/usr/lib/x86_64-linux-gnu'),
  ];
  const libDir = candidates.find((candidate) => existsSync(resolve(candidate, 'libnss3.so')));
  if (libDir) env.LD_LIBRARY_PATH = `${libDir}${env.LD_LIBRARY_PATH ? `:${env.LD_LIBRARY_PATH}` : ''}`;
  if (existsSync('/home/liang/.local/share/fonts')) env.XDG_DATA_HOME = '/home/liang/.local/share';
  return env;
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

export async function launchAuditBrowser(): Promise<Browser> {
  return chromium.launch({
    headless: true,
    executablePath: chromiumExecutablePath(),
    env: browserEnv(),
    args: [
      '--no-sandbox',
      '--disable-dev-shm-usage',
      '--disable-extensions',
      '--disable-background-networking',
      '--disable-sync',
      '--mute-audio',
      '--disable-gpu',
    ],
  });
}

export function extractAttributionInBrowser(): BrowserFragmentRecord[] {
  const pathForCell = (cell: HTMLTableCellElement, table: HTMLTableElement): string => {
    const parts: string[] = [];
    let current: Element | null = cell;
    while (current) {
      if (current === table) {
        parts.unshift('table');
        break;
      }
      const parent = current.parentElement;
      const tag = current.tagName.toLowerCase();
      const self: Element = current;
      if (['thead', 'tbody', 'tfoot', 'colgroup', 'caption'].includes(tag)) {
        parts.unshift(tag);
      } else if (parent) {
        const sameTag = Array.from(parent.children).filter((child) => child.nodeType === 1 && child.tagName === self.tagName);
        const index = sameTag.indexOf(self) + 1;
        parts.unshift(`${tag}:nth-of-type(${index})`);
      } else {
        parts.unshift(tag);
      }
      current = current.parentElement;
    }
    return parts.join('>');
  };

  const cellRecord = (cell: HTMLTableCellElement): Omit<BrowserTextRecord, 'text'> => {
    const row = cell.closest('tr') as HTMLTableRowElement | null;
    const table = cell.closest('table') as HTMLTableElement;
    return {
      rowIndex: row?.rowIndex ?? Number(cell.dataset.gridRow ?? 0),
      rowSegment: row?.dataset.rowSegment ?? '',
      cellOrdinal: Number(cell.dataset.cellOrdinal ?? cell.cellIndex + 1),
      cellPath: pathForCell(cell, table),
      gridRow: Number(cell.dataset.gridRow ?? row?.rowIndex ?? 0),
      gridCol: Number(cell.dataset.gridCol ?? cell.cellIndex),
      role: cell.dataset.role ?? '',
      rowspan: cell.rowSpan,
      colspan: cell.colSpan,
    };
  };

  return Array.from(document.querySelectorAll<HTMLElement>('.probe-card')).map((card) => {
    const table = card.querySelector<HTMLTableElement>('table');
    if (!table) return { fragmentId: card.dataset.probeFragmentId ?? '', textItems: [], links: [] };
    const textItems: BrowserTextRecord[] = [];
    const walker = document.createTreeWalker(table, NodeFilter.SHOW_TEXT);
    let node: Node | null;
    while ((node = walker.nextNode())) {
      const value = node.nodeValue ?? '';
      if (!value.trim()) continue;
      const parentElement = node.parentElement;
      const cell = parentElement?.closest<HTMLTableCellElement>('td,th');
      if (!cell) continue;
      textItems.push({ text: value, ...cellRecord(cell) });
    }
    const links: BrowserLinkRecord[] = Array.from(table.querySelectorAll<HTMLAnchorElement>('a[href]')).map((anchor) => {
      const cell = anchor.closest<HTMLTableCellElement>('td,th') as HTMLTableCellElement;
      return {
        linkText: anchor.textContent ?? '',
        href: anchor.getAttribute('href') ?? '',
        text: anchor.textContent ?? '',
        ...cellRecord(cell),
      };
    });
    return { fragmentId: card.dataset.probeFragmentId ?? '', textItems, links };
  });
}

export interface BrowserComparisonMismatch {
  fragmentId: string;
  kind: 'text' | 'link' | 'count' | 'record';
  message: string;
  expected?: unknown;
  actual?: unknown;
}

export function compareBrowserRecords(references: FragmentReference[], records: BrowserFragmentRecord[]): {
  checked: number;
  mismatchCount: number;
  mismatches: BrowserComparisonMismatch[];
} {
  const recordById = new Map(records.map((record) => [record.fragmentId, record]));
  const mismatches: BrowserComparisonMismatch[] = [];
  let checked = 0;

  for (const expected of references) {
    const record = recordById.get(expected.fragmentId);
    if (!record) {
      mismatches.push({ fragmentId: expected.fragmentId, kind: 'record', message: 'Chromium 探针缺少该合法片段' });
      continue;
    }
    checked += 1;
    const expectedTexts = expected.items.filter((item) => item.kind === 'text');
    if (expectedTexts.length !== record.textItems.length) {
      mismatches.push({
        fragmentId: expected.fragmentId,
        kind: 'count',
        message: `browser text count ${record.textItems.length} != reference ${expectedTexts.length}`,
        expected: expectedTexts.length,
        actual: record.textItems.length,
      });
    }
    const textCount = Math.min(expectedTexts.length, record.textItems.length);
    for (let index = 0; index < textCount; index += 1) {
      const exp = expectedTexts[index];
      const act = record.textItems[index];
      const fields: Array<keyof BrowserTextRecord> = ['text', 'cellPath', 'rowSegment', 'rowIndex', 'cellOrdinal', 'gridRow', 'gridCol', 'role', 'rowspan', 'colspan'];
      for (const field of fields) {
        if (String(exp[field]) !== String(act[field])) {
          mismatches.push({
            fragmentId: expected.fragmentId,
            kind: 'text',
            message: `text[${index}] ${field} mismatch for ${exp.text.slice(0, 40)}`,
            expected: exp[field],
            actual: act[field],
          });
        }
      }
    }

    const expectedLinks = expected.items.filter((item) => item.kind === 'link');
    if (expectedLinks.length !== record.links.length) {
      mismatches.push({
        fragmentId: expected.fragmentId,
        kind: 'count',
        message: `browser link count ${record.links.length} != reference ${expectedLinks.length}`,
        expected: expectedLinks.length,
        actual: record.links.length,
      });
    }
    const linkCount = Math.min(expectedLinks.length, record.links.length);
    for (let index = 0; index < linkCount; index += 1) {
      const exp = expectedLinks[index];
      const act = record.links[index];
      for (const field of ['text', 'href', 'cellPath', 'rowSegment', 'gridRow', 'gridCol', 'role'] as const) {
        if (String(exp[field]) !== String(act[field])) {
          mismatches.push({
            fragmentId: expected.fragmentId,
            kind: 'link',
            message: `link[${index}] ${field} mismatch for ${exp.href}`,
            expected: exp[field],
            actual: act[field],
          });
        }
      }
    }
  }

  return { checked, mismatchCount: mismatches.length, mismatches: mismatches.slice(0, 200) };
}

export async function runLabAudit(browser: Browser, baseUrl: string, scale: 400 | 1200): Promise<BrowserAuditResult> {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text().slice(0, 500));
  });
  page.on('pageerror', (error) => pageErrors.push(String(error).slice(0, 800)));
  await page.goto(`${baseUrl}/lab.html?batch=${scale}`, { waitUntil: 'load', timeout: 30000 });
  await page.waitForFunction(() => (window as unknown as { __labReady?: boolean }).__labReady === true, { timeout: 30000 });
  await page.waitForTimeout(250);
  const records = await page.evaluate('window.__extractAttribution()') as BrowserFragmentRecord[];
  await page.close();
  return { records, consoleErrors, pageErrors };
}
