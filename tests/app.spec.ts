import { test, expect, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const ROOT = process.cwd();

interface OracleReason {
  category: string;
  field: string;
}

interface OracleRecord {
  index: number;
  recordNo: string;
  caseId: string;
  cells: Record<string, string>;
  verdict: 'pass' | 'quarantine';
  expectedReasons: OracleReason[];
}

interface Oracle {
  headers: string[];
  records: OracleRecord[];
}

const oracle50 = JSON.parse(
  readFileSync(join(ROOT, 'data/oracle/tensile_records_50.expected.json'), 'utf8'),
) as Oracle;
const oracle500 = JSON.parse(
  readFileSync(join(ROOT, 'data/oracle/tensile_records_500.expected.json'), 'utf8'),
) as Oracle;

interface DomRow {
  index: number;
  cells: Record<string, string>;
  verdictText: string;
}

async function collectDomRows(page: Page): Promise<DomRow[]> {
  return page.evaluate(() => {
    return Array.from(document.querySelectorAll<HTMLTableRowElement>('tr[data-row-index]')).map((tr) => {
      const cells: Record<string, string> = {};
      tr.querySelectorAll<HTMLTableCellElement>('td.field-cell[data-field]').forEach((td) => {
        const field = td.dataset.field ?? '';
        cells[field] = td.querySelector<HTMLElement>('[data-cell-text]')?.textContent ?? '';
      });
      return {
        index: Number(tr.dataset.rowIndex),
        cells,
        verdictText: tr.querySelector<HTMLElement>('[data-verdict]')?.textContent ?? '',
      };
    });
  });
}

async function loadDataset(page: Page, scale: '50' | '500'): Promise<void> {
  await page.goto('/');
  await page.getByTestId(`load-${scale}`).click();
  await expect(page.locator(`tr[data-row-index="${scale}"]`)).toBeVisible();
  await expect(page.getByTestId('batch-meta')).toContainText('记录数：');
}

test.describe('拉伸试验记录预览台', () => {
  test('500 条：单元格可见文本与期望逐字符一致、零原生结构、零误隔离且性能达标', async ({ page }) => {
    await loadDataset(page, '500');

    const snapshot = await page.evaluate(() => window.__TENSILE_PREVIEW__?.snapshot());
    expect(snapshot, '调试快照可用').not.toBeNull();
    expect(snapshot?.counts).toEqual({ total: 500, pass: 450, quarantine: 50, fieldViolations: 50 });
    expect(snapshot?.auditCap).toBe(48);
    expect(snapshot?.auditTotal).toBe(64);
    expect(snapshot?.auditReturned).toBe(48);
    expect(snapshot!.timing!.p95Ms).toBeLessThanOrEqual(12);
    expect(snapshot!.timing!.maxMs).toBeLessThanOrEqual(40);

    const domRows = await collectDomRows(page);
    expect(domRows).toHaveLength(500);

    const mismatches: string[] = [];
    let falseIsolated = 0;
    for (const expected of oracle500.records) {
      const dom = domRows[expected.index - 1];
      if (!dom || dom.index !== expected.index) {
        mismatches.push(`记录 ${expected.index} DOM 行缺失或序号错位`);
        continue;
      }
      for (const header of oracle500.headers) {
        const actual = dom.cells[header];
        if (actual !== expected.cells[header]) {
          mismatches.push(
            `#${expected.index}(${expected.caseId}) 字段「${header}」文本不一致：期望 ${JSON.stringify(expected.cells[header].slice(0, 60))} 实际 ${JSON.stringify(
              (actual ?? '').slice(0, 60),
            )}`,
          );
        }
      }
      const view = snapshot?.records[expected.index - 1];
      if (expected.verdict === 'pass') {
        if (view?.rowVerdict !== 'pass' || (view?.reasons.length ?? 0) !== 0) falseIsolated += 1;
      } else {
        expect(view?.rowVerdict).toBe('quarantine');
        for (const wanted of expected.expectedReasons) {
          const hit = view?.reasons.some((r) => r.category === wanted.category && r.field === wanted.field);
          expect(hit, `#${expected.index} 应命中 ${wanted.category}@${wanted.field}`).toBeTruthy();
        }
      }
    }

    expect(mismatches, mismatches.slice(0, 10).join('\n')).toEqual([]);
    expect(falseIsolated, '合法记录被误隔离数必须为零').toBe(0);

    const domAudit = await page.evaluate(() => window.__TENSILE_PREVIEW__?.probeDom());
    expect(domAudit?.fieldCellCount).toBe(500 * oracle500.headers.length);
    expect(domAudit?.forbiddenTagsInFieldCells).toEqual([]);
    expect(domAudit?.eventAttributes).toEqual([]);
    expect(domAudit?.structureCount).toBe(0);
    expect(domAudit?.elementsInsideFieldCells.every((item) => item.tag === 'span')).toBe(true);

    const globalAudit = await page.evaluate(() => {
      const table = document.getElementById('preview-table');
      if (!table) return { onAttributes: 0, scriptTags: 0 };
      let onAttributes = 0;
      for (const element of Array.from(table.querySelectorAll('*'))) {
        for (const attr of Array.from(element.attributes)) {
          if (/^on/i.test(attr.name)) onAttributes += 1;
        }
      }
      return { onAttributes, scriptTags: table.querySelectorAll('script').length };
    });
    expect(globalAudit.onAttributes).toBe(0);
    expect(globalAudit.scriptTags).toBe(0);

    const b02 = oracle500.records.find((r) => r.caseId === 'B02')!;
    const b02Cell = await page.evaluate((index) => {
      const td = document.querySelector<HTMLTableCellElement>(`tr[data-row-index="${index}"] td.field-cell[data-field="备注"]`);
      return {
        text: td?.querySelector('[data-cell-text]')?.textContent ?? '',
        childElementCount: td?.querySelector('[data-cell-text]')?.children.length ?? -1,
        hasImg: Boolean(td?.querySelector('img')),
      };
    }, b02.index);
    expect(b02Cell.text).toBe(b02.cells['备注']);
    expect(b02Cell.childElementCount).toBe(0);
    expect(b02Cell.hasImg).toBe(false);
  });

  test('重复导入与上下滚动后结论和可见文本保持不变', async ({ page }) => {
    await loadDataset(page, '500');
    const before = await collectDomRows(page);

    const repeatSignature = await page.evaluate(async () => {
      const api = window.__TENSILE_PREVIEW__!;
      const first = api.snapshot()!;
      const csv = await (await fetch('/data/tensile_records_500.csv')).text();
      const second = await api.importText('tensile_records_500.csv', csv);
      const signature = (s: NonNullable<ReturnType<typeof api.snapshot>>) =>
        JSON.stringify(s.records.map((r) => [r.index, r.rowVerdict, r.cells]));
      return { same: signature(first) === signature(second), p95: second.timing?.p95Ms ?? 0 };
    });
    expect(repeatSignature.same).toBe(true);
    expect(repeatSignature.p95).toBeLessThanOrEqual(12);

    const scroller = page.locator('#table-scroll');
    await scroller.evaluate((el) => {
      el.scrollTop = el.scrollHeight;
    });
    await page.waitForTimeout(200);
    await page.mouse.move(700, 500);
    for (let i = 0; i < 6; i += 1) {
      await page.mouse.wheel(0, 2400);
      await page.waitForTimeout(60);
    }
    await scroller.evaluate((el) => {
      el.scrollTop = 0;
    });
    await page.waitForTimeout(200);
    for (let i = 0; i < 6; i += 1) {
      await page.mouse.wheel(0, -2400);
      await page.waitForTimeout(60);
    }

    const after = await collectDomRows(page);
    expect(after).toEqual(before);

    await page.getByTestId('repeat-check').click();
    await expect(page.getByTestId('repeat-check-result')).toContainText('全部一致');
  });

  test('本地文件导入 50 条档：含多行、空白与控制字符记录逐字符一致', async ({ page }) => {
    await page.goto('/');
    await page.getByTestId('file-input').setInputFiles(join(ROOT, 'public/data/tensile_records_50.csv'));
    await expect(page.locator('tr[data-row-index="50"]')).toBeVisible();
    await expect(page.getByTestId('count-pass')).toHaveText('30');
    await expect(page.getByTestId('count-quarantine')).toHaveText('20');

    const rows = await collectDomRows(page);
    for (const expected of oracle50.records) {
      const dom = rows[expected.index - 1];
      for (const header of oracle50.headers) {
        expect(dom.cells[header], `#${expected.index} ${expected.caseId} 字段 ${header}`).toBe(expected.cells[header]);
      }
    }

    const c06 = oracle50.records.find((r) => r.caseId === 'C06')!;
    expect(c06.cells['备注']).toContain('\n');
    expect(c06.cells['备注']).toContain('\t');
    const c06Text = await page.evaluate((index) => {
      return document.querySelector(`tr[data-row-index="${index}"] td[data-field="备注"] [data-cell-text]`)?.textContent ?? '';
    }, c06.index);
    expect(c06Text).toBe(c06.cells['备注']);

    const b13 = oracle50.records.find((r) => r.caseId === 'B13')!;
    expect(b13.cells['样品名称']).toContain('\u0001');
    const b13Name = await page.evaluate((index) => {
      return document.querySelector(`tr[data-row-index="${index}"] td[data-field="样品名称"] [data-cell-text]`)?.textContent ?? '';
    }, b13.index);
    expect(b13Name).toBe(b13.cells['样品名称']);
  });

  test('隔离记录详情给出类别依据且原始内容/源片段逐字符回读', async ({ page }) => {
    await loadDataset(page, '50');

    await page.getByTestId('detail-open-31').click();
    const drawer = page.locator('.drawer');
    await expect(drawer).toBeVisible();
    await expect(drawer).toContainText('#31 · TR-20261211-031');
    await expect(drawer).toContainText('markup-structure');
    await expect(drawer).toContainText('标记结构');

    const decoded = await page.locator('textarea[aria-label="备注还原文本"]').inputValue();
    const sourceFragment = await page.locator('textarea[aria-label="备注CSV源片段"]').inputValue();
    const b01 = oracle50.records.find((r) => r.caseId === 'B01')!;
    expect(decoded).toBe(b01.cells['备注']);
    expect(sourceFragment).toBe('"<script>alert(""xss"")</script>"');

    await page.getByRole('button', { name: '关闭详情' }).click();
    await expect(drawer).toBeHidden();

    await page.getByTestId('detail-open-43').click();
    await expect(page.locator('.drawer')).toContainText('control-character');
    const sampleDecoded = await page.locator('textarea[aria-label="样品名称还原文本"]').inputValue();
    const sampleFragment = await page.locator('textarea[aria-label="样品名称CSV源片段"]').inputValue();
    const b13 = oracle50.records.find((r) => r.caseId === 'B13')!;
    expect(sampleDecoded).toBe(b13.cells['样品名称']);
    expect(sampleFragment).toBe(b13.cells['样品名称']);
  });

  test('审计摘要回读有上限，按序号定位可跳转到对应隔离行', async ({ page }) => {
    await loadDataset(page, '500');
    const page0 = await page.evaluate(() => window.__TENSILE_PREVIEW__!.getAuditPage(0, 500));
    expect(page0?.entries).toHaveLength(48);
    expect(page0?.nextCursor).toBe(48);
    const page1 = await page.evaluate(() => window.__TENSILE_PREVIEW__!.getAuditPage(48, 48));
    expect(page1?.entries).toHaveLength(16);
    expect(page1?.nextCursor).toBeNull();

    await page.getByTestId('audit-locate-31').first().click();
    await expect(page.locator('.drawer')).toBeVisible();
    await expect(page.locator('.drawer-header h2')).toContainText('#31');
    await page.locator('.drawer').getByRole('button', { name: '关闭详情' }).click();
  });

  test('字段格式说明可在页面内打开且与工程文档同源', async ({ page }) => {
    await page.goto('/');
    await page.getByTestId('open-spec').click();
    const dialog = page.locator('.modal');
    await expect(dialog).toBeVisible();
    const text = await dialog.locator('.spec-pre').textContent();
    expect(text).toContain('同源规范 v1.0');
    expect(text).toContain('H₂SO₄');
    expect(text).toContain('control-character');
    expect(text).toContain('AUDIT_CAP = 48');
    const docText = readFileSync(join(ROOT, 'docs/field-format.md'), 'utf8');
    expect(text).toBe(docText);
    await page.getByRole('button', { name: '关闭' }).first().click();
  });

  test('可预览记录可导出为台账 CSV，条数等于通过记录数', async ({ page }) => {
    await loadDataset(page, '50');
    const downloadPromise = page.waitForEvent('download');
    await page.getByTestId('export-ledger').click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toContain('通过台账');
    const savedPath = await download.path();
    expect(savedPath).toBeTruthy();
    const content = readFileSync(savedPath as string, 'utf8');
    expect(content).toContain('记录序号,样品名称');
    const recordNos = content.match(/TR-20261211-\d{3}/g) ?? [];
    expect(new Set(recordNos).size).toBe(30);
  });
});
