/**
 * 验收基准：同一构建在弱网/常速 × 笔记本/大屏 × base/三倍规模 下
 * 测量首屏字节、TTI、预连接复用、分片字节与平移重复取得比例。
 */
import type { Browser } from 'playwright';
import {
  LAPTOP, WIDE, WEAK_NET, NORMAL_NET, ORIGIN_HOSTS, PRECONNECT_ORIGINS,
  ensureServer, fetchAccessLog, launchBrowser, newThrottledContext, waitForServer,
  writeJsonReport, type NetworkProfile, type Viewport,
} from './lib.js';

const KIB = 1024;

interface AccessRecord {
  origin: string;
  url: string;
  kind: string;
  status: number;
  wireBytes: number;
  phase: string;
}

interface CaseResult {
  caseId: string;
  network: string;
  viewport: string;
  scale: string;
  ttiMs: number;
  firstScreenBytes: number;
  firstScreenShardBytes: number;
  preconnect: { declared: number; reused: number; reuseRatio: number; unused: number; details: unknown };
  pan: { totalTileBytes: number; duplicateBytes: number; duplicateRatio: number; requests: number };
  functional: Record<string, unknown>;
  pass: boolean;
  failures: string[];
}

function originUrl(key: string): string {
  return `http://${ORIGIN_HOSTS[key]}`;
}

async function resetAccessLog(): Promise<void> {
  // 每次用例使用独立浏览器上下文；服务端日志在场景开始前清空。
  await fetch('http://127.0.0.1:8080/__access', { method: 'POST' }).catch(() => undefined);
}

async function getAccessRecords(): Promise<AccessRecord[]> {
  return (await fetchAccessLog()) as AccessRecord[];
}

async function runCase(args: {
  browser: Browser;
  profile: NetworkProfile;
  viewport: Viewport;
  scale: string;
  panLimit: number;
  ttiLimitMs: number;
  byteLimitKiB: number;
}): Promise<CaseResult> {
  const { browser, profile, viewport, scale } = args;
  const caseId = `${profile.name}__${viewport.name}__${scale}`;
  await resetAccessLog();

  const { context, network, page } = await newThrottledContext(browser, profile, viewport);
  const consoleErrors: string[] = [];
  page.on('pageerror', (err) => consoleErrors.push(String(err)));

  const navStart = Date.now();
  await page.goto(`http://127.0.0.1:8080/?scale=${scale}`, { waitUntil: 'commit' });
  await page.waitForFunction(() => (window as unknown as { __appReady?: boolean }).__appReady === true, {
    timeout: 20000,
  });
  const ttiMs = await page.evaluate(() => (window as unknown as { __ttiMs: number }).__ttiMs);
  const ttiWall = navStart + ttiMs;

  // 等所有在途响应落盘到服务端访问日志。
  await page.waitForTimeout(400);
  const firstScreenRecords = (await getAccessRecords()).filter((r) => r.status === 200);

  const firstScreenBytes = firstScreenRecords.reduce((s, r) => s + r.wireBytes, 0);
  const shardRecords = firstScreenRecords.filter((r) => r.kind === 'tile' || r.kind === 'font');
  const firstScreenShardBytes = shardRecords.reduce((s, r) => s + r.wireBytes, 0);

  // —— 预连接复用：以每个被声明来源在首屏是否承载 >=1 个真实请求判定 ——
  const preconnectDetails = PRECONNECT_ORIGINS.map((key) => {
    const url = originUrl(key);
    const requests = firstScreenRecords.filter((r) => r.origin === url);
    const conns = network.connectionsByOrigin.get(url);
    return {
      origin: key,
      requestCount: requests.length,
      wireBytes: requests.reduce((s, r) => s + r.wireBytes, 0),
      distinctConnections: conns ? conns.size : 0,
      // 同一来源首屏连接数明显小于请求数，说明预连接被复用而非逐请求重建。
      connectionReuse: conns ? requests.length / Math.max(1, conns.size) : 0,
      reused: requests.length > 0,
    };
  });
  const reusedCount = preconnectDetails.filter((d) => d.reused).length;
  const unusedCount = preconnectDetails.length - reusedCount;

  // —— 功能正确性（读数归属、无记录标注、楼层完整性） ——
  const functional = await page.evaluate(() => {
    const w = window as unknown as {
      __dashboard?: { state: { rows: Array<{ floorCode: string; buildingName: string }> } };
    };
    const rows = document.querySelectorAll('.floor-row').length;
    const mountedBuildings = document.querySelectorAll('.building-col[data-mounted="1"]').length;
    const noRecord = document.querySelectorAll('.no-record').length;
    const faultCells = document.querySelectorAll('.fault.has-fault').length;
    const headings = [...document.querySelectorAll('.building-head h2')].map((el) => el.textContent);
    const codes = [...document.querySelectorAll('.floor-code')].map((el) => el.textContent);
    const emptyCodes = codes.filter((c) => !c).length;
    return {
      rows,
      mountedBuildings,
      noRecord,
      faultCells,
      headings,
      emptyCodes,
      stateRows: w.__dashboard?.state.rows.length ?? 0,
    };
  });

  // —— 视口平移：从首屏位置依次滚过相邻三栋楼（用独立日志区间度量） ——
  const pan = await measurePan(page);

  const result: CaseResult = {
    caseId,
    network: profile.name,
    viewport: viewport.name,
    scale,
    ttiMs: Math.round(ttiWall - navStart),
    firstScreenBytes,
    firstScreenShardBytes,
    preconnect: {
      declared: preconnectDetails.length,
      reused: reusedCount,
      reuseRatio: reusedCount / preconnectDetails.length,
      unused: unusedCount,
      details: preconnectDetails,
    },
    pan: {
      totalTileBytes: pan.totalTileBytes,
      duplicateBytes: pan.duplicateBytes,
      duplicateRatio: pan.totalTileBytes === 0 ? 0 : pan.duplicateBytes / pan.totalTileBytes,
      requests: pan.requests,
    },
    functional: { ...functional, afterPanFunctional: pan.afterFunctional, consoleErrors },
    pass: false,
    failures: [],
  };

  evaluateThresholds(result, args);
  await context.close();
  return result;
}

/**
 * 平移专项度量：
 *  - 记录平移开始前已取得的瓦片集合；
 *  - 依次滚动覆盖相邻三栋楼，收集 pan/background-fill 阶段的瓦片响应；
 *  - 已取得瓦片若再次整份返回即计为重复字节。
 */
async function measurePan(page: import('playwright').Page): Promise<{
  totalTileBytes: number;
  duplicateBytes: number;
  requests: number;
  afterFunctional: { mountedBuildings: number; rows: number };
}> {
  const beforePan = await getAccessRecords();
  const knownTiles = new Set(
    beforePan.filter((r) => r.kind === 'tile').map((r) => r.url.split('&_phase')[0]),
  );

  await page.evaluate(() => {
    const scroller = document.getElementById('pan-viewport')!;
    scroller.scrollTo({ left: 0 });
  });

  // 视口依次跨越相邻三栋楼（每栋列宽 320px），逐步触发其瓦片与状态分片。
  await page.evaluate(async () => {
    const scroller = document.getElementById('pan-viewport')!;
    const step = 340;
    for (let i = 1; i <= 3; i++) {
      scroller.scrollTo({ left: scroller.scrollLeft + step, behavior: 'instant' as ScrollBehavior });
      scroller.dispatchEvent(new Event('scroll'));
      await new Promise((r) => setTimeout(r, 650));
    }
    // 回扫到已浏览区域：内存缓存命中，任何瓦片都不得被再次整份取得。
    for (let i = 1; i <= 3; i++) {
      scroller.scrollTo({ left: Math.max(0, scroller.scrollLeft - step), behavior: 'instant' as ScrollBehavior });
      scroller.dispatchEvent(new Event('scroll'));
      await new Promise((r) => setTimeout(r, 500));
    }
  });
  await page.waitForTimeout(700);

  const afterPan = await getAccessRecords();
  const panTileRecords = afterPan.filter(
    (r) => r.kind === 'tile' && (r.phase === 'pan' || r.phase === 'background-fill'),
  );
  let duplicateBytes = 0;
  let totalTileBytes = 0;
  for (const rec of panTileRecords) {
    const key = rec.url.split('&_phase')[0];
    totalTileBytes += rec.wireBytes;
    if (knownTiles.has(key)) duplicateBytes += rec.wireBytes;
  }

  const afterFunctional = await page.evaluate(() => ({
    mountedBuildings: document.querySelectorAll('.building-col[data-mounted="1"]').length,
    rows: document.querySelectorAll('.floor-row').length,
  }));
  return { totalTileBytes, duplicateBytes, requests: panTileRecords.length, afterFunctional };
}

function evaluateThresholds(result: CaseResult, args: {
  panLimit: number;
  ttiLimitMs: number;
  byteLimitKiB: number;
}): void {
  const f = result.failures;
  if (result.ttiMs > args.ttiLimitMs) f.push(`TTI ${result.ttiMs}ms > ${args.ttiLimitMs}ms`);
  if (result.firstScreenBytes > args.byteLimitKiB * KIB) {
    f.push(`首屏字节 ${result.firstScreenBytes} > ${args.byteLimitKiB}KiB`);
  }
  if (result.preconnect.reuseRatio < 0.8) f.push('预连接复用率 < 80%');
  if (result.preconnect.unused > 1) f.push('未复用预连接来源 > 1');
  const coversShardSources = (result.preconnect.details as Array<{ origin: string; reused: boolean }>)
    .filter((d) => d.origin === 'tiles' || d.origin === 'fonts')
    .every((d) => d.reused);
  if (!coversShardSources) f.push('被复用来源未覆盖瓦片与字体主要字节来源');
  if (result.firstScreenShardBytes > 520 * KIB) f.push('分片字节 > 520KiB');
  if (result.pan.duplicateRatio > args.panLimit) {
    f.push(`平移重复率 ${(result.pan.duplicateRatio * 100).toFixed(1)}% > ${args.panLimit * 100}%`);
  }
  const fn = result.functional as Record<string, unknown>;
  if ((fn.emptyCodes as number) > 0) f.push('存在空楼层代号');
  if ((fn.consoleErrors as string[]).length > 0) f.push('页面报错');
  result.pass = f.length === 0;
}

async function main(): Promise<void> {
  const { child: server } = await ensureServer();
  try {
    await waitForServer();
    const browser = await launchBrowser();
    const results: CaseResult[] = [];

    const matrix: Array<{
      profile: NetworkProfile; viewport: Viewport; scale: string;
      panLimit: number; ttiLimitMs: number; byteLimitKiB: number;
    }> = [
      // 弱网 × 笔记本 × base：核心验收档。
      { profile: WEAK_NET, viewport: LAPTOP, scale: 'base', panLimit: 0.15, ttiLimitMs: 2600, byteLimitKiB: 900 },
      // 常速 × 笔记本 × base。
      { profile: NORMAL_NET, viewport: LAPTOP, scale: 'base', panLimit: 0.15, ttiLimitMs: 2600, byteLimitKiB: 900 },
      // 常速 × 2560 大屏 × base（平移重复率上限放宽到 25%）。
      { profile: NORMAL_NET, viewport: WIDE, scale: 'base', panLimit: 0.25, ttiLimitMs: 2600, byteLimitKiB: 900 },
      // 弱网 × 笔记本 × 三倍规模。
      { profile: WEAK_NET, viewport: LAPTOP, scale: 'scale3x', panLimit: 0.15, ttiLimitMs: 2600 * 1.35, byteLimitKiB: 900 * 1.2 },
      // 常速 × 大屏 × 三倍规模（同构建覆盖范围不缩减）。
      { profile: NORMAL_NET, viewport: WIDE, scale: 'scale3x', panLimit: 0.25, ttiLimitMs: 2600 * 1.35, byteLimitKiB: 900 * 1.2 },
    ];

    for (const item of matrix) {
      const r = await runCase({ browser, ...item });
      results.push(r);
      console.log(`[case] ${r.caseId} pass=${r.pass} tti=${r.ttiMs}ms bytes=${(r.firstScreenBytes / KIB).toFixed(1)}KiB`);
    }

    // 规模增幅判定（要求 6）。
    const weakBase = results.find((r) => r.network === WEAK_NET.name && r.scale === 'base')!;
    const weak3x = results.find((r) => r.network === WEAK_NET.name && r.scale === 'scale3x')!;
    const scaleCheck = {
      ttiGrowth: weak3x.ttiMs / weakBase.ttiMs,
      byteGrowth: weak3x.firstScreenBytes / weakBase.firstScreenBytes,
      ttiWithin135: weak3x.ttiMs / weakBase.ttiMs <= 1.35,
      bytesWithin120: weak3x.firstScreenBytes / weakBase.firstScreenBytes <= 1.2,
    };

    const allPass = results.every((r) => r.pass) && scaleCheck.ttiWithin135 && scaleCheck.bytesWithin120;
    const report = { generatedAt: new Date().toISOString(), allPass, scaleCheck, results };
    const file = writeJsonReport('benchmark', report);
    console.log(`\n报告: ${file}`);
    console.log(`规模增幅: TTI x${scaleCheck.ttiGrowth.toFixed(2)} 字节 x${scaleCheck.byteGrowth.toFixed(2)}`);
    console.log(`总体结论: ${allPass ? 'PASS ✅' : 'FAIL ❌'}`);
    if (!allPass) process.exitCode = 1;
    await browser.close();
  } finally {
    server?.kill();
  }
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
