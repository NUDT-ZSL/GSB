import { expect, test, type Page } from "@playwright/test";

async function ready(page: Page): Promise<void> {
  await page.goto("/?sample=base", { waitUntil: "domcontentloaded" });
  await page.waitForSelector('html[data-app-ready="true"]', { timeout: 15_000 });
  await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => resolve())));
}

async function activeRowState(page: Page) {
  return page.evaluate(() => {
    const row = document.activeElement?.closest<HTMLElement>(".roast-row") ?? null;
    const rowRect = row?.getBoundingClientRect();
    const scrollRect = document.getElementById("table-scroll")?.getBoundingClientRect();
    const snapshot = window.__ROAST__?.snapshot();
    return {
      rowId: row?.dataset.batchId ?? null,
      activeId: snapshot?.activeBatchId ?? null,
      activeIndex: snapshot?.activeIndex ?? -1,
      visible: Boolean(
        rowRect &&
          scrollRect &&
          rowRect.top >= scrollRect.top + 46 &&
          rowRect.bottom <= scrollRect.bottom + 2,
      ),
      tabIndex: row?.tabIndex ?? null,
    };
  });
}

test.describe("烘焙批次核对工作台", () => {
  test("覆盖空、单批、数千和三倍样本且不渲染全部行", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ready(page);

    const base = await page.evaluate(() => window.__ROAST__.snapshot());
    expect(base.sampleCount).toBe(3000);
    expect(base.filteredCount).toBe(3000);
    expect(base.renderedRowCount).toBeGreaterThan(0);
    expect(base.renderedRowCount).toBeLessThan(40);
    expect(await page.locator(".roast-row").count()).toBe(base.renderedRowCount);

    for (const label of ["批次编号", "烘焙日期", "豆种与处理法", "投豆量", "脱水率", "温度曲线摘要", "风味评分", "批次备注", "核对操作"]) {
      await expect(page.locator(".table-header-row").getByText(label, { exact: true })).toBeVisible();
    }

    const firstNoteLength = await page.locator('.roast-row[data-batch-id="RB-20260902-00001"] .note-text').textContent();
    expect(firstNoteLength?.length ?? 0).toBeGreaterThanOrEqual(300);

    await page.getByTestId("sample-single").click();
    await expect(page.locator("html")).toHaveAttribute("data-sample", "single");
    await expect(page.locator(".roast-row")).toHaveCount(1);
    const single = await page.evaluate(() => window.__ROAST__.snapshot());
    expect(single.sampleCount).toBe(1);
    expect(single.activeBatchId).toBe("RB-20260902-00001");
    const singleNote = await page.locator(".roast-row .note-text").textContent();
    expect(singleNote?.length ?? 0).toBeGreaterThanOrEqual(300);

    await page.getByTestId("sample-empty").click();
    await expect(page.getByTestId("empty-state")).toBeVisible();
    await expect(page.locator(".roast-row")).toHaveCount(0);
    await expect(page.locator(".table-header-row")).toBeVisible();

    await page.getByTestId("sample-triple").click();
    await expect(page.locator("html")).toHaveAttribute("data-sample", "triple");
    const triple = await page.evaluate(() => window.__ROAST__.snapshot());
    expect(triple.sampleCount).toBe(9000);
    expect(triple.renderedRowCount).toBeLessThan(40);
  });

  test("直接打开三倍 URL 时样本按钮和根属性同步", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/?sample=triple", { waitUntil: "domcontentloaded" });
    await page.waitForSelector('html[data-app-ready="true"]', { timeout: 15_000 });
    await expect(page.locator("html")).toHaveAttribute("data-sample", "triple");
    await expect(page.getByTestId("sample-triple")).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByTestId("sample-base")).toHaveAttribute("aria-pressed", "false");
    const snapshot = await page.evaluate(() => window.__ROAST__.snapshot());
    expect(snapshot.profile).toBe("triple");
    expect(snapshot.sampleCount).toBe(9000);
  });

  test("桌面视口逐行键盘导航始终焦点行与可见行一致", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ready(page);

    for (let move = 0; move < 70; move += 1) {
      await page.keyboard.press("ArrowDown");
      const state = await activeRowState(page);
      expect(state.rowId).toBe(state.activeId);
      expect(state.visible).toBe(true);
      expect(state.tabIndex).toBe(0);
    }

    await page.keyboard.press("Home");
    let state = await activeRowState(page);
    expect(state.activeIndex).toBe(0);
    expect(state.rowId).toBe("RB-20260902-00001");

    for (let move = 0; move < 12; move += 1) await page.keyboard.press("ArrowUp");
    state = await activeRowState(page);
    expect(state.activeIndex).toBe(0);
    expect(state.rowId).toBe("RB-20260902-00001");
  });

  test("触屏平板视口逐行导航保持一致并可横向查看全部列", async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: 1024, height: 768 }, hasTouch: true });
    const page = await context.newPage();
    await ready(page);

    for (let move = 0; move < 60; move += 1) {
      await page.keyboard.press("ArrowDown");
      const state = await activeRowState(page);
      expect(state.rowId).toBe(state.activeId);
      expect(state.visible).toBe(true);
    }

    const scrollWidth = await page.locator("#table-scroll").evaluate((element) => element.scrollWidth);
    const clientWidth = await page.locator("#table-scroll").evaluate((element) => element.clientWidth);
    expect(scrollWidth).toBeGreaterThan(clientWidth);
    await context.close();
  });

  test("日期与状态筛选、重置和空结果正确", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ready(page);

    await page.getByTestId("filter-date").selectOption("2026-09-02");
    await expect(page.getByTestId("filter-summary")).toContainText("100 条");
    const dateState = await page.evaluate(() => window.__ROAST__.snapshot());
    expect(dateState.filteredCount).toBe(100);

    await page.getByTestId("filter-status").selectOption("approved");
    await expect(page.getByTestId("empty-state")).toBeVisible();
    const emptyFilter = await page.evaluate(() => window.__ROAST__.snapshot());
    expect(emptyFilter.filteredCount).toBe(0);

    await page.getByTestId("filter-reset").click();
    await expect(page.getByTestId("empty-state")).toBeHidden();
    const resetState = await page.evaluate(() => window.__ROAST__.snapshot());
    expect(resetState.filteredCount).toBe(3000);
    expect(resetState.filters.date).toBe("all");
    expect(resetState.filters.status).toBe("all");
  });

  test("详情记录台账，重开恢复批次并在三倍样本中按 ID 回指", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await ready(page);

    for (let move = 0; move < 5; move += 1) await page.keyboard.press("ArrowDown");
    const target = await activeRowState(page);
    expect(target.activeIndex).toBe(5);

    await page.locator(".roast-row.is-active [data-action='detail']").click();
    await expect(page.getByTestId("detail-panel")).toBeVisible();
    await expect(page.getByTestId("detail-panel")).toContainText(target.rowId as string);
    await page.locator("#review-note-input").fill("E2E 核对备注：曲线与标签一致");
    await page.locator("[data-review-status='approved']").click();
    await expect(page.getByTestId("ledger-count")).toHaveText("1");
    await page.locator("#save-and-next").click();
    await page.evaluate(() => window.__ROAST__.flush());

    const beforeReload = await page.evaluate(() => {
      const ledger = window.__ROAST__.getLedger();
      return { cursor: ledger.cursorBatchId, entryId: Object.keys(ledger.entries)[0] };
    });
    expect(beforeReload.cursor).not.toBe(target.rowId);

    await page.reload({ waitUntil: "domcontentloaded" });
    await ready(page);
    await page.waitForTimeout(250);
    const restored = await page.evaluate(() => window.__ROAST__.snapshot());
    expect(restored.activeBatchId).toBe(beforeReload.cursor);

    await page.getByTestId("ledger-open").click();
    await expect(page.getByTestId("ledger-dialog")).toBeVisible();
    await expect(page.getByTestId("ledger-dialog")).toContainText(beforeReload.entryId);
    await page.locator("#ledger-close").click();

    await page.getByTestId("sample-triple").click();
    await expect(page.locator("html")).toHaveAttribute("data-sample", "triple");
    const tripleLedger = await page.evaluate(() => window.__ROAST__.getLedger());
    expect(tripleLedger.entries[beforeReload.entryId]).toBeTruthy();
    expect(tripleLedger.entries[beforeReload.entryId]?.batchId).toBe(beforeReload.entryId);
  });
});
