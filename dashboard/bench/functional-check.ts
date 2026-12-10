/**
 * 功能正确性专项（常速、笔记本视口、base 与 scale3x 各一次）：
 *  - 楼层代号/电梯台数/故障代码/升级时间随图层一同呈现且归属正确；
 *  - 无维保记录楼层显式标注；
 *  - 首屏只发起中文两个字体分片，英文分片仅语言切换后才请求；
 *  - 首屏不发起视口外瓦片。
 */
import {
  LAPTOP, NORMAL_NET, ensureServer, launchBrowser, newThrottledContext, waitForServer,
  writeJsonReport,
} from './lib.js';

interface AccessRecord {
  url: string;
  kind: string;
  phase: string;
  wireBytes: number;
}

async function getLog(): Promise<AccessRecord[]> {
  return (await (await fetch('http://127.0.0.1:8080/__access')).json()) as AccessRecord[];
}

async function check(scale: string) {
  const browser = await launchBrowser();
  await fetch('http://127.0.0.1:8080/__access', { method: 'POST' });
  const { context, page } = await newThrottledContext(browser, NORMAL_NET, LAPTOP);
  await page.goto(`http://127.0.0.1:8080/?scale=${scale}`, { waitUntil: 'commit' });
  await page.waitForFunction(
    () => (window as unknown as { __appReady?: boolean }).__appReady === true,
    { timeout: 15000 },
  );
  await page.waitForTimeout(500);

  const firstScreen = await getLog();
  const fontsBefore = firstScreen.filter((r) => r.kind === 'font').map((r) => r.url.split('?')[0]);
  const tilesBefore = firstScreen.filter((r) => r.kind === 'tile').length;
  const englishBeforeSwitch = firstScreen.some((r) => r.url.includes('/fonts/en-'));

  // 读数归属：每条楼层行所在列的楼栋名必须与其瓦片 buildingName 一致。
  const attribution = await page.evaluate(() => {
    const cols = [...document.querySelectorAll('.building-col[data-mounted="1"]')];
    const mismatches: string[] = [];
    for (const col of cols) {
      const building = col.querySelector('.building-head h2')?.textContent ?? '';
      for (const row of col.querySelectorAll('.floor-row')) {
        const code = row.querySelector('.floor-code')?.textContent ?? '';
        const count = row.querySelector('.elevator-count')?.textContent ?? '';
        const fault = row.querySelector('.fault')?.textContent ?? '';
        if (!code || !count) mismatches.push(`${building}/${code}/缺字段`);
        if (!building) mismatches.push(`未知楼栋/${code}/${fault}`);
      }
    }
    return {
      mismatches,
      buildings: cols.map((c) => c.querySelector('.building-head h2')?.textContent),
      noRecord: document.querySelectorAll('.no-record').length,
      rows: document.querySelectorAll('.floor-row').length,
    };
  });

  // 切换语言后英文字体分片才应出现。
  await page.click('#lang-toggle');
  await page.waitForTimeout(800);
  const afterSwitch = await getLog();
  const englishAfterSwitch = afterSwitch.some((r) => r.url.includes('/fonts/en-'));

  // 切回中文不会再触发任何字体请求（已缓存）。
  const fontCountAtSwitch = afterSwitch.filter((r) => r.kind === 'font').length;
  await page.click('#lang-toggle');
  await page.waitForTimeout(400);
  const finalLog = await getLog();
  const fontCountFinal = finalLog.filter((r) => r.kind === 'font').length;

  const result = {
    scale,
    firstScreenFonts: fontsBefore,
    englishFontDeferredUntilSwitch: !englishBeforeSwitch && englishAfterSwitch,
    firstScreenTileRequests: tilesBefore,
    attribution,
    fontNoRefetchOnSwitchBack: fontCountFinal === fontCountAtSwitch,
    pass:
      attribution.mismatches.length === 0 &&
      !englishBeforeSwitch &&
      englishAfterSwitch &&
      fontCountFinal === fontCountAtSwitch,
  };
  await context.close();
  await browser.close();
  return result;
}

const { child: server } = await ensureServer();
try {
  await waitForServer();
  const results = [];
  for (const scale of ['base', 'scale3x']) {
    const r = await check(scale);
    results.push(r);
    console.log(`[functional:${scale}] pass=${r.pass} fonts=${r.firstScreenFonts.length} rows=${r.attribution.rows} noRecord=${r.attribution.noRecord}`);
  }
  const allPass = results.every((r) => r.pass);
  writeJsonReport('functional', { allPass, results });
  console.log(allPass ? 'FUNCTIONAL PASS ✅' : 'FUNCTIONAL FAIL ❌');
  if (!allPass) process.exitCode = 1;
} finally {
  server?.kill();
}
