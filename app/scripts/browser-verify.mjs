import { chromium } from 'playwright';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { startStaticServer } from './static-server.mjs';

/**
 * 真实浏览器交叉验证：
 * - 三处视图渲染 DOM 不含任何内联 style 属性（要求 2：不整体内联）
 * - getComputedStyle 的字号/行距/颜色/缩进与 attribution-report.json 一致
 * - 同一 data-wb-id 跨视图计算样式完全相同（跨视图零翻转的浏览器侧证据）
 */

const PORT = Number(process.env.PORT ?? 4184);
const DIST_DIR = join(process.cwd(), 'dist');
const VIEWS = [
  { id: 'catalog', file: 'catalog.html' },
  { id: 'article', file: 'article.html' },
  { id: 'formula', file: 'formula.html' },
];

const PROP_MAP = {
  fontSize: 'font-size',
  lineHeight: 'line-height',
  color: 'color',
  paddingLeft: 'padding-left',
};

function normalizeColor(value) {
  const match = value.match(/rgba?\(([^)]+)\)/);
  if (!match) {
    return value;
  }
  const parts = match[1].split(',').map((part) => part.trim());
  const rgb = parts.slice(0, 3).map((part) => Number(part));
  return `#${rgb.map((part) => part.toString(16).padStart(2, '0')).join('')}`;
}

async function collectView(page) {
  return page.evaluate(() => {
    const result = {};
    const elements = document.querySelectorAll('[data-wb-id]');
    for (const element of elements) {
      const id = element.getAttribute('data-wb-id');
      const computed = window.getComputedStyle(element);
      result[id] = {
        hasInlineStyle: element.hasAttribute('style'),
        fontSize: computed.fontSize,
        lineHeight: computed.lineHeight,
        color: computed.color,
        paddingLeft: computed.paddingLeft,
      };
    }
    return result;
  });
}

async function main() {
  const server = await startStaticServer(DIST_DIR, PORT);
  const browser = await chromium.launch();
  const failures = [];

  try {
    const perView = {};
    for (const view of VIEWS) {
      const page = await browser.newPage();
      await page.goto(`http://localhost:${PORT}/${view.file}`, {
        waitUntil: 'networkidle',
      });
      await page.waitForSelector('html[data-wb-readable="true"]');
      perView[view.id] = await collectView(page);
      await page.close();
    }

    const report = JSON.parse(
      readFileSync(join(DIST_DIR, 'attribution-report.json'), 'utf8'),
    );

    // 1) 无内联 style。
    for (const [viewId, collected] of Object.entries(perView)) {
      for (const [id, styles] of Object.entries(collected)) {
        if (styles.hasInlineStyle) {
          failures.push(`${viewId}/${id} 存在内联 style 属性`);
        }
      }
    }

    // 2) 跨视图计算样式一致。
    const ids = Object.keys(perView.article).sort();
    for (const id of ids) {
      const baseline = perView.catalog[id];
      for (const viewId of ['article', 'formula']) {
        const other = perView[viewId][id];
        for (const prop of Object.keys(PROP_MAP)) {
          let a = baseline[prop];
          let b = other[prop];
          if (prop === 'color') {
            a = normalizeColor(a);
            b = normalizeColor(b);
          }
          if (a !== b) {
            failures.push(`${id} ${prop} 跨视图翻转: catalog=${a} ${viewId}=${b}`);
          }
        }
      }
    }

    // 3) 计算样式与归属报告一致（article 视图抽样全部元素）。
    for (const elementReport of report.elements) {
      if (elementReport.view !== 'article' || elementReport.tag === '#text') {
        continue;
      }
      const actual = perView.article[elementReport.elementId];
      if (!actual) {
        failures.push(`${elementReport.elementId} 未在浏览器渲染`);
        continue;
      }
      for (const entry of elementReport.entries) {
        let computed = actual[entry.prop];
        if (entry.prop === 'color') {
          computed = normalizeColor(computed);
        }
        if (entry.prop === 'lineHeight') {
          // 报告使用无单位倍数（如 1.7），浏览器计算值为像素（如 27.2px）。
          const ratio = Number.parseFloat(entry.effectiveValue);
          if (entry.effectiveValue === 'normal') {
            // normal 可能保留为关键字或被解析为像素，两种都合法。
            const asPx = Number.parseFloat(computed);
            if (computed !== 'normal' && !(Number.isFinite(asPx) && asPx > 0)) {
              failures.push(
                `${elementReport.elementId}.${entry.prop} normal 行距解析异常: ${computed}`,
              );
            }
            continue;
          }
          const expectedPx = ratio * Number.parseFloat(actual.fontSize);
          if (Number.isFinite(expectedPx)) {
            if (Math.abs(Number.parseFloat(computed) - expectedPx) > 0.5) {
              failures.push(
                `${elementReport.elementId}.${entry.prop} 报告=${entry.effectiveValue} 浏览器=${computed}`,
              );
            }
            continue;
          }
        }
        if (computed !== entry.effectiveValue) {
          failures.push(
            `${elementReport.elementId}.${entry.prop} 报告=${entry.effectiveValue} 浏览器=${computed}`,
          );
        }
      }
    }

    const summary = {
      checkedElementIds: ids.length,
      views: VIEWS.map((view) => view.id),
      inlineStyleElements: failures.filter((item) => item.includes('内联')).length,
      crossViewFlips: failures.filter((item) => item.includes('翻转')).length,
      reportMismatches: failures.filter((item) => item.includes('报告=')).length,
      failures,
      verdict: failures.length === 0 ? 'PASS' : 'FAIL',
    };
    console.log(JSON.stringify(summary, null, 2));
    if (failures.length > 0) {
      process.exitCode = 1;
    }
  } finally {
    await browser.close();
    server.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
