// 发布产物线索检查清单：通过本地静态服务的真实 HTTP 响应逐条核对，
// 统计“可取得”的映射线索条目数（验收要求为 0）。
// 同时扫描 dist 磁盘清单作为旁证，但结论以 HTTP 实际响应为准。

import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const DEFAULT_DIST = resolve(__dirname, '..', 'dist');

const PRAGMA_RE = /\/\/[#@]\s*sourceMappingURL\s*=|\/\/[#@]\s*sourceURL\s*=/;
const SOURCE_PATH_RE = /["'=(]\s*\/?src\/[A-Za-z0-9_./-]+\.(?:tsx?|jsx?|mjs|vue)\b|node_modules\/[A-Za-z0-9_./-]+/;
const SOURCEMAP_REF_RE = /sourceMappingURL\s*=\s*([^\s*]+)/;

const PROBE_PATHS = [
  '/@vite/client',
  '/@fs/',
  '/src/main.ts',
  '/src/main.tsx',
  '/src/main.js',
  '/vite.config.ts',
  '/vite.config.js',
  '/tsconfig.json',
  '/package.json',
  '/manifest.json',
  '/assets/manifest.json',
  '/.map',
];

async function fetchResponse(url, init) {
  try {
    const response = await fetch(url, init);
    const text = await response.text();
    return { status: response.status, headers: response.headers, text, ok: response.ok };
  } catch (error) {
    return { status: 0, headers: new Headers(), text: String(error), ok: false };
  }
}

function listFilesRecursive(root) {
  const files = [];
  const walk = (dir) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else files.push(full);
    }
  };
  try {
    walk(root);
  } catch {
    // dist 尚不存在时返回空
  }
  return files;
}

function extractAssetUrls(html, baseUrl) {
  const urls = new Set();
  const attributeRe = /(?:src|href)\s*=\s*["']([^"']+)["']/g;
  let match;
  while ((match = attributeRe.exec(html)) !== null) {
    const value = match[1];
    if (value.startsWith('data:') || value.startsWith('#') || value.startsWith('http://') || value.startsWith('https://')) {
      if (value.startsWith(baseUrl)) urls.add(value);
      continue;
    }
    try {
      urls.add(new URL(value, baseUrl).href);
    } catch {
      // ignore
    }
  }
  return [...urls];
}

export async function runClueCheck(baseUrl, distDir = DEFAULT_DIST) {
  const base = baseUrl.replace(/\/$/, '');
  const checkedAt = new Date().toISOString();
  const items = [];
  const resources = [];
  const findings = [];

  const index = await fetchResponse(`${base}/`);
  resources.push({ url: `${base}/`, status: index.status, bytes: Buffer.byteLength(index.text), contentType: index.headers.get('content-type') });
  if (index.status !== 200) {
    throw new Error(`线索检查无法获取首页 ${base}/：HTTP ${index.status}`);
  }

  const assetUrls = extractAssetUrls(index.text, base).filter((url) => /\.(?:js|mjs|css|svg|png|woff2?)(?:\?|$)/.test(url));
  const codeUrls = assetUrls.filter((url) => /\.(?:js|mjs|css)(?:\?|$)/.test(url));

  for (const url of codeUrls) {
    const response = await fetchResponse(url);
    resources.push({ url, status: response.status, bytes: Buffer.byteLength(response.text), contentType: response.headers.get('content-type') });
  }

  // CLUE-01：每个代码资产对应的 .map 是否可取得且为 source map。
  const mapProbes = [];
  for (const url of codeUrls) {
    const mapUrl = `${url.split('?')[0]}.map`;
    const response = await fetchResponse(mapUrl);
    const isMap = response.status === 200 && /"version"\s*:\s*3/.test(response.text) && /"sources"\s*:/.test(response.text);
    mapProbes.push({ url: mapUrl, status: response.status, obtainable: isMap });
    if (isMap) findings.push(`source map 可取得：${mapUrl}`);
  }
  items.push({
    id: 'CLUE-01-SOURCEMAP-FILES',
    title: '构建产物附带可取得的 Source Map（可直接还原源码模块）',
    obtainable: mapProbes.some((probe) => probe.obtainable),
    probes: mapProbes,
  });

  // CLUE-02：代码内容中的 sourceMappingURL / sourceURL 指令。
  const pragmaHits = [];
  for (const url of codeUrls) {
    const response = await fetchResponse(url);
    if (PRAGMA_RE.test(response.text)) {
      const ref = response.text.match(SOURCEMAP_REF_RE)?.[1] ?? 'pragma';
      pragmaHits.push({ url, status: response.status, evidence: ref });
      findings.push(`sourceMapping 指令：${url} -> ${ref}`);
    }
  }
  items.push({
    id: 'CLUE-02-MAP-PRAGMA',
    title: 'JS/CSS 含 sourceMappingURL 或 sourceURL 映射指令',
    obtainable: pragmaHits.length > 0,
    probes: pragmaHits,
  });

  // CLUE-03：代码中残留 src/ 源码路径或 node_modules 模块路径。
  const pathHits = [];
  for (const url of codeUrls) {
    const response = await fetchResponse(url);
    if (SOURCE_PATH_RE.test(response.text)) {
      const sample = response.text.match(SOURCE_PATH_RE)?.[0] ?? 'path';
      pathHits.push({ url, status: response.status, evidence: sample.slice(0, 120) });
      findings.push(`源码路径线索：${url} :: ${sample}`);
    }
  }
  items.push({
    id: 'CLUE-03-SOURCE-PATHS',
    title: '代码残留 src/ 源文件或 node_modules 模块路径映射',
    obtainable: pathHits.length > 0,
    probes: pathHits,
  });

  // CLUE-04：开发服务器路径 / 工程配置 / Vite manifest 可经静态服务取得。
  const configProbes = [];
  for (const path of PROBE_PATHS) {
    const url = `${base}${path}`;
    const response = await fetchResponse(url);
    const obtainable = response.status === 200 && response.text.length > 0;
    configProbes.push({ url, status: response.status, obtainable });
    if (obtainable) findings.push(`受限/配置路径可访问：${path} HTTP ${response.status}`);
  }
  items.push({
    id: 'CLUE-04-DEV-CONFIG-PATHS',
    title: 'Vite 开发路径、工程配置或 manifest 可被静态服务响应',
    obtainable: configProbes.some((probe) => probe.obtainable),
    probes: configProbes,
  });

  // CLUE-05：响应头暴露可反推技术栈/内部框架的字段。
  const headerHits = [];
  for (const url of [`${base}/`, ...codeUrls]) {
    const response = await fetchResponse(url, { method: 'HEAD' });
    const poweredBy = response.headers.get('x-powered-by');
    const server = response.headers.get('server');
    if (poweredBy || (server && !/^$/.test(server))) {
      headerHits.push({ url, xPoweredBy: poweredBy, server });
      findings.push(`响应头线索：${url} x-powered-by=${poweredBy} server=${server}`);
    }
  }
  items.push({
    id: 'CLUE-05-TECH-HEADERS',
    title: '响应头暴露服务器/框架指纹（X-Powered-By / Server）',
    obtainable: headerHits.length > 0,
    probes: headerHits,
  });

  // CLUE-06：dist 磁盘上存在 .map 或未打包的 src 源码（旁证）。
  const diskFiles = listFilesRecursive(distDir);
  const diskMaps = diskFiles.filter((file) => file.endsWith('.map')).map((file) => relative(distDir, file));
  const diskSourceLike = diskFiles
    .filter((file) => /[/\\]src[/\\]/.test(file) && /\.(ts|tsx|vue)$/.test(file))
    .map((file) => relative(distDir, file));
  const diskClue = diskMaps.length + diskSourceLike.length;
  items.push({
    id: 'CLUE-06-DISK-MAP-AND-SRC',
    title: '发布目录内存在 source map 或未打包 TypeScript 源码',
    obtainable: diskClue > 0,
    probes: [
      ...diskMaps.map((file) => ({ file, kind: 'sourcemap' })),
      ...diskSourceLike.map((file) => ({ file, kind: 'source' })),
    ],
  });

  const obtainableItems = items.filter((item) => item.obtainable);
  return {
    baseUrl: base,
    distDir,
    checkedAt,
    checklistSize: items.length,
    obtainableCount: obtainableItems.length,
    items,
    findings,
    resources,
    diskFileCount: diskFiles.length,
  };
}

async function main() {
  const baseUrl = process.argv[2] ?? 'http://127.0.0.1:8123';
  const report = await runClueCheck(baseUrl, DEFAULT_DIST);
  console.log(`线索清单 ${report.checklistSize} 项，可取得条目 ${report.obtainableCount}`);
  for (const item of report.items) {
    console.log(`  [${item.obtainable ? 'FOUND' : 'CLEAN'}] ${item.id} ${item.title}`);
  }
  if (report.findings.length) {
    console.log('发现线索：');
    for (const finding of report.findings) console.log(`  - ${finding}`);
  }
  process.exit(report.obtainableCount === 0 ? 0 : 1);
}

const isMain = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) main().catch((error) => { console.error(error); process.exit(1); });
