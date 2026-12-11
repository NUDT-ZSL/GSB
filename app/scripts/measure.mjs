import { chromium } from 'playwright';
import { readdirSync, statSync } from 'node:fs';
import { join, extname } from 'node:path';
import { execFileSync } from 'node:child_process';
import { startStaticServer } from './static-server.mjs';
import { scanReleaseArtifacts } from './dist-helpers/release-scan.mjs';

/**
 * 真实 Chromium 观测（要求 4、5、6）：
 * - 首屏可读时刻：导航开始 -> 正文可见文字可读（html[data-wb-readable]），p95
 * - 网络两档：常规 / 受限，CDP Network.emulateNetworkConditions
 * - 首屏字节：article 首屏实际取得的 CSS+JS 编码字节，同时给磁盘原始字节
 * - 归属裁定耗时：window.__wbTimeAttribution，片段提交 -> 结论返回，p95
 * - 页面进程内存：CDP Performance.getMetrics 的 JS 堆 + 渲染进程 RSS 峰值
 */

const MODE = process.argv[2] ?? 'baseline';
const DIST_DIR = join(process.cwd(), 'dist');
const ITERATIONS = Number(process.env.MEASURE_ITERATIONS ?? 31);
const PORT = Number(process.env.PORT ?? 4183);

const NETWORK_PROFILES = {
  regular: {
    label: '常规网络',
    downloadThroughput: 1.6 * 1024 * 1024,
    uploadThroughput: 750 * 1024,
    latency: 150,
  },
  restricted: {
    label: '受限网络',
    downloadThroughput: 400 * 1024,
    uploadThroughput: 400 * 1024,
    latency: 400,
  },
};

const STYLE_SCRIPT_EXT = new Set(['.css', '.js', '.mjs']);

function percentile(values, p) {
  const sortedValues = [...values].sort((a, b) => a - b);
  const index = Math.min(
    sortedValues.length - 1,
    Math.ceil((p / 100) * sortedValues.length) - 1,
  );
  return sortedValues[index];
}

function sumFileBytes(dir, predicate) {
  let total = 0;
  const walk = (current) => {
    for (const entry of readdirSync(current)) {
      const fullPath = join(current, entry);
      if (statSync(fullPath).isDirectory()) {
        walk(fullPath);
      } else if (predicate(fullPath)) {
        total += statSync(fullPath).size;
      }
    }
  };
  walk(dir);
  return total;
}

async function measureReadability(browser, profileName, profile) {
  const samples = [];
  let firstScreenResponses = [];

  for (let iteration = 0; iteration < ITERATIONS; iteration += 1) {
    const context = await browser.newContext();
    const page = await context.newPage();
    const client = await context.newCDPSession(page);
    await client.send('Network.enable');
    await client.send('Network.emulateNetworkConditions', {
      offline: false,
      downloadThroughput: profile.downloadThroughput,
      uploadThroughput: profile.uploadThroughput,
      latency: profile.latency,
    });

    const responses = [];
    client.on('Network.responseReceived', (event) => {
      const pathname = new URL(event.response.url).pathname;
      if (STYLE_SCRIPT_EXT.has(extname(pathname))) {
        responses.push({
          path: pathname,
          encoded: event.response.encodedDataLength,
        });
      }
    });

    const navigationStart = Date.now();
    await page.goto(`http://localhost:${PORT}/article.html`, {
      waitUntil: 'domcontentloaded',
    });
    await page.waitForSelector('html[data-wb-readable="true"]', { timeout: 15000 });
    samples.push(Date.now() - navigationStart);
    firstScreenResponses = responses;
    await context.close();
  }

  return {
    profile: profileName,
    p95ReadableMs: percentile(samples, 95),
    medianReadableMs: percentile(samples, 50),
    firstScreenEncodedBytes: firstScreenResponses.reduce(
      (sum, item) => sum + item.encoded,
      0,
    ),
    firstScreenResponses,
  };
}

async function measureAttributionTiming(browser) {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto(`http://localhost:${PORT}/article.html`, {
    waitUntil: 'networkidle',
  });
  await page.waitForSelector('html[data-wb-readable="true"]');

  const timing = await page.evaluate(async (runs) => {
    const samples = [];
    for (let index = 0; index < runs; index += 1) {
      samples.push(window.__wbTimeAttribution(window.__wbFragments, `measure-${index}`));
    }
    const sortedValues = [...samples].sort((a, b) => a - b);
    const p95Index = Math.min(
      sortedValues.length - 1,
      Math.ceil(0.95 * sortedValues.length) - 1,
    );
    return {
      p95Ms: sortedValues[p95Index],
      medianMs: sortedValues[Math.floor(sortedValues.length / 2)],
      runs: sortedValues.length,
    };
  }, 128);

  await context.close();
  return timing;
}

function readRssBytes(pid) {
  try {
    const rssKb = execFileSync('ps', ['-o', 'rss=', '-p', String(pid)], {
      encoding: 'utf8',
    }).trim();
    return Number(rssKb) * 1024;
  } catch {
    return 0;
  }
}

async function measureMemory(browser) {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto(`http://localhost:${PORT}/article.html`, {
    waitUntil: 'networkidle',
  });
  await page.waitForSelector('html[data-wb-readable="true"]');
  const client = await context.newCDPSession(page);
  await client.send('Performance.enable');

  let peakJsHeapBytes = 0;
  let peakJsHeapTotalBytes = 0;
  for (let index = 0; index < 16; index += 1) {
    const metrics = await client.send('Performance.getMetrics');
    const used = metrics.metrics.find((item) => item.name === 'JSHeapUsedSize');
    const total = metrics.metrics.find((item) => item.name === 'JSHeapTotalSize');
    if (used) {
      peakJsHeapBytes = Math.max(peakJsHeapBytes, used.value);
    }
    if (total) {
      peakJsHeapTotalBytes = Math.max(peakJsHeapTotalBytes, total.value);
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }

  // Playwright 该版本不暴露 browser.process()，改用系统进程表枚举 Chromium 渲染进程。
  const descendantPids = listChromiumRendererPids();
  let peakRendererRssBytes = 0;
  for (const pid of descendantPids) {
    peakRendererRssBytes = Math.max(peakRendererRssBytes, readRssBytes(pid));
  }

  await context.close();
  return {
    peakJsHeapMiB: peakJsHeapBytes / 1024 / 1024,
    peakJsHeapTotalMiB: peakJsHeapTotalBytes / 1024 / 1024,
    peakRendererRssMiB: peakRendererRssBytes / 1024 / 1024,
    observedPids: descendantPids,
  };
}

function listChromiumRendererPids() {
  try {
    const output = execFileSync('ps', ['-eo', 'pid=,args='], {
      encoding: 'utf8',
    });
    return output
      .split('\n')
      .filter((line) => line.includes('chrome') && line.includes('--type=renderer'))
      .map((line) => Number(line.trim().split(/\s+/)[0]))
      .filter((pid) => Number.isFinite(pid) && pid > 0);
  } catch {
    return [];
  }
}

async function main() {
  const server = await startStaticServer(DIST_DIR, PORT);
  const browser = await chromium.launch();

  try {
    const network = [];
    for (const [profileName, profile] of Object.entries(NETWORK_PROFILES)) {
      network.push(await measureReadability(browser, profileName, profile));
    }

    const attributionTiming = await measureAttributionTiming(browser);
    const memory = await measureMemory(browser);
    const scan = scanReleaseArtifacts(DIST_DIR);
    const onDiskStyleScriptBytes = sumFileBytes(join(DIST_DIR, 'assets'), (file) =>
      STYLE_SCRIPT_EXT.has(extname(file)),
    );

    const result = {
      mode: MODE,
      iterations: ITERATIONS,
      measuredAt: new Date().toISOString(),
      network: network.map((entry) => ({
        profile: entry.profile,
        p95ReadableMs: entry.p95ReadableMs,
        medianReadableMs: entry.medianReadableMs,
        firstScreenEncodedBytes: entry.firstScreenEncodedBytes,
        firstScreenEncodedKiB: entry.firstScreenEncodedBytes / 1024,
        firstScreenResponses: entry.firstScreenResponses,
      })),
      attributionTiming,
      memory,
      bytes: {
        onDiskStyleScriptBytes,
        onDiskStyleScriptKiB: onDiskStyleScriptBytes / 1024,
      },
      releaseScan: {
        namesChecked: scan.namesChecked,
        hitCount: scan.hitCount,
      },
    };

    const outputJson = JSON.stringify(result, null, 2);
    console.log(outputJson);
    const { writeFileSync, mkdirSync } = await import('node:fs');
    const auditDir = join(process.cwd(), 'release-audit');
    mkdirSync(auditDir, { recursive: true });
    writeFileSync(join(auditDir, `measure.${MODE}.json`), outputJson);
  } finally {
    await browser.close();
    server.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
