import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Browser, BrowserContext, CDPSession } from 'playwright';
import { chromium } from 'playwright';

const here = dirname(fileURLToPath(import.meta.url));
export const ROOT = resolve(here, '..');
export const REPORTS = resolve(ROOT, 'reports');
mkdirSync(REPORTS, { recursive: true });

export const ORIGIN_HOSTS: Record<string, string> = {
  static: '127.0.0.1:8080',
  tiles: '127.0.0.1:8081',
  fonts: '127.0.0.1:8082',
  status: '127.0.0.1:8083',
};

export const PRECONNECT_ORIGINS = ['tiles', 'fonts', 'status'] as const;

export interface NetworkProfile {
  name: string;
  // 字节/秒（CDP Network.emulateNetworkConditions 使用字节单位）
  downloadBytesPerSec: number;
  uploadBytesPerSec: number;
  latencyMs: number;
  offline: boolean;
}

// 1.5 Mbps = 1_500_000 bit/s ≈ 187_500 B/s；RTT 160ms。
export const WEAK_NET: NetworkProfile = {
  name: 'weak-1.5mbps-rtt160',
  downloadBytesPerSec: 187_500,
  uploadBytesPerSec: 62_500,
  latencyMs: 160,
  offline: false,
};

export const NORMAL_NET: NetworkProfile = {
  name: 'normal',
  downloadBytesPerSec: -1,
  uploadBytesPerSec: -1,
  latencyMs: 0,
  offline: false,
};

export interface Viewport {
  name: 'laptop' | 'wide';
  width: number;
  height: number;
}

export const LAPTOP: Viewport = { name: 'laptop', width: 1366, height: 768 };
export const WIDE: Viewport = { name: 'wide', width: 2560, height: 1440 };

export interface RequestEvent {
  requestId: string;
  url: string;
  origin: string;
  kind: string;
  phase: string;
  status: number;
  wireBytes: number;
  fromDiskCache: boolean;
  connectionId: string;
  finishedAt: number;
}

export interface CollectedNetwork {
  requests: RequestEvent[];
  // origin -> 使用到的连接 id 集合（用于度量连接复用）
  connectionsByOrigin: Map<string, Set<string>>;
}

export function startServer() {
  // 若外部已有同版本服务在监听则复用，调用方不应 kill 复用进程。
  const child = spawn(
    process.execPath,
    ['--import', 'tsx/esm', resolve(ROOT, 'server/dev-server.ts')],
    {
      cwd: ROOT,
      stdio: ['ignore', 'pipe', 'pipe'],
      env: process.env,
    },
  );
  child.stdout.on('data', () => undefined);
  child.stderr.on('data', (d) => process.stderr.write(d));
  return child;
}

export async function ensureServer(): Promise<{ child: ReturnType<typeof startServer> | null }> {
  try {
    const res = await fetch('http://127.0.0.1:8080/app.js');
    if (res.ok) return { child: null };
  } catch {
    // 端口未监听，落到下面启动。
  }
  return { child: startServer() };
}

export async function waitForServer(timeoutMs = 8000): Promise<void> {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch('http://127.0.0.1:8080/app.js');
      if (res.ok) return;
    } catch {
      await new Promise((r) => setTimeout(r, 150));
    }
  }
  throw new Error('server did not start');
}

export function launchBrowser(): Promise<Browser> {
  const libDir = resolve(ROOT, '.locallibs/usr/lib/x86_64-linux-gnu');
  return chromium.launch({
    headless: true,
    env: {
      ...process.env,
      LD_LIBRARY_PATH: `${libDir}:${process.env.LD_LIBRARY_PATH ?? ''}`,
      // 子进程彻底绕过系统代理，直连本地四个来源。
      HTTP_PROXY: '',
      HTTPS_PROXY: '',
      http_proxy: '',
      https_proxy: '',
      NO_PROXY: '127.0.0.1,localhost',
      no_proxy: '127.0.0.1,localhost',
    },
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--no-proxy-server'],
  });
}

export async function newThrottledContext(
  browser: Browser,
  profile: NetworkProfile,
  viewport: Viewport,
): Promise<{ context: BrowserContext; client: CDPSession; network: CollectedNetwork; page: import('playwright').Page }> {
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    // 每次上下文独立，确保冷缓存、冷连接。
    bypassCSP: false,
  });
  const page = await context.newPage();
  const client = await context.newCDPSession(page);
  await client.send('Network.enable');
  await client.send('Network.setCacheDisabled', { cacheDisabled: true });
  await client.send('Network.emulateNetworkConditions', {
    offline: profile.offline,
    latency: profile.latencyMs,
    downloadThroughput: profile.downloadBytesPerSec,
    uploadThroughput: profile.uploadBytesPerSec,
  });

  const network: CollectedNetwork = {
    requests: [],
    connectionsByOrigin: new Map(),
  };
  const responseStatus = new Map<string, number>();
  const requestMeta = new Map<string, { url: string; connectionId: string; origin: string }>();
  const encodedLength = new Map<string, number>();

  client.on('Network.requestWillBeSent', (event) => {
    const origin = originOf(event.request.url);
    if (!origin) return;
    requestMeta.set(event.requestId, {
      url: event.request.url,
      connectionId: String((event as unknown as { connectionId?: number }).connectionId ?? ''),
      origin,
    });
  });

  client.on('Network.responseReceived', (event) => {
    responseStatus.set(event.requestId, event.response.status);
    const meta = requestMeta.get(event.requestId);
    const origin = meta?.origin ?? originOf(event.response.url);
    if (!origin) return;
    const conn =
      meta?.connectionId ||
      String(
        (event.response as unknown as { connectionId?: number | string }).connectionId ?? '',
      );
    if (!network.connectionsByOrigin.has(origin)) network.connectionsByOrigin.set(origin, new Set());
    if (conn) network.connectionsByOrigin.get(origin)!.add(conn);
  });

  // 每个数据块累加压缩后真实字节，作为浏览器实际收到字节的主口径。
  client.on('Network.dataReceived', (event) => {
    const prev = encodedLength.get(event.requestId) ?? 0;
    encodedLength.set(event.requestId, prev + (event.encodedDataLength ?? 0));
  });

  client.on('Network.loadingFinished', (event) => {
    const meta = requestMeta.get(event.requestId);
    if (!meta) return;
    const { url, origin, connectionId } = meta;
    if (!origin) return;
    network.requests.push({
      requestId: event.requestId,
      url,
      origin,
      kind: kindOf(url),
      phase: phaseOf(url),
      status: responseStatus.get(event.requestId) ?? 0,
      wireBytes: encodedLength.get(event.requestId) ?? event.encodedDataLength ?? 0,
      fromDiskCache: false,
      connectionId,
      finishedAt: Number(event.timestamp) * 1000,
    });
  });

  return { context, client, network, page };
}

function originOf(url: string): string | null {
  try {
    return new URL(url).origin;
  } catch {
    return null;
  }
}

function kindOf(url: string): string {
  if (url.includes('/tiles/')) return 'tile';
  if (url.includes('/fonts/')) return 'font';
  if (url.includes('/status/shard/')) return 'status';
  if (url.includes('/status/manifest')) return 'manifest';
  if (url.includes('/status/summary/')) return 'status';
  return 'static';
}

function phaseOf(url: string): string {
  try {
    return new URL(url).searchParams.get('_phase') ?? 'general';
  } catch {
    return 'general';
  }
}

export async function fetchAccessLog(): Promise<unknown[]> {
  const res = await fetch('http://127.0.0.1:8080/__access');
  return res.json() as Promise<unknown[]>;
}

export function writeJsonReport(name: string, data: unknown): string {
  const file = resolve(REPORTS, `${name}.json`);
  writeFileSync(file, JSON.stringify(data, null, 2));
  return file;
}
