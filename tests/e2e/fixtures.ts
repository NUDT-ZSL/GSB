import { spawn, type ChildProcess } from 'node:child_process';
import { existsSync, readFileSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import type { Page } from '@playwright/test';

export const PORT = Number(process.env.PORT || 4173);
export const BASE_URL = `http://127.0.0.1:${PORT}`;
export const DIST = join(process.cwd(), 'dist');
export const REQUEST_LOG = join(DIST, '.request-log.ndjson');

export const startStaticServer = (): ChildProcess => {
  if (existsSync(REQUEST_LOG)) rmSync(REQUEST_LOG);
  const proc = spawn(process.execPath, ['scripts/static-server.mjs', 'dist'], {
    cwd: process.cwd(),
    env: { ...process.env, PORT: String(PORT), REQUEST_LOG },
    stdio: ['ignore', 'pipe', 'inherit'],
  });
  return proc;
};

export const waitForServer = async (timeoutMs = 10_000): Promise<void> => {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`${BASE_URL}/index.html`);
      if (res.ok) return;
    } catch {
      await new Promise((r) => setTimeout(r, 100));
    }
  }
  throw new Error('静态服务未在超时内就绪');
};

export const stopServer = (proc: ChildProcess): Promise<void> =>
  new Promise((resolve) => {
    proc.on('exit', () => resolve());
    proc.kill('SIGTERM');
  });

export interface NetworkObservation {
  outbound: string[];
  requests: string[];
}

export const attachObservers = async (page: Page): Promise<void> => {
  await page.addInitScript(() => {
    const events: Array<{ id: string; kind: string; detail: string; at: number }> = [];
    (window as unknown as { __runtimeEvents: typeof events }).__runtimeEvents = events;
    (window as unknown as { __xssCanary: (id: string) => void }).__xssCanary = (id: string) => {
      events.push({ id, kind: 'script-execution', detail: `canary:${id}`, at: Date.now() });
    };
    window.addEventListener('error', (event) => {
      events.push({ id: 'window-error', kind: 'script-execution', detail: String(event.message), at: Date.now() });
    });
  });
};

export const readRequestLog = (): Array<{ path: string; host: string; referer: string | null }> => {
  if (!existsSync(REQUEST_LOG)) return [];
  return readFileSync(REQUEST_LOG, 'utf8')
    .split('\n')
    .filter(Boolean)
    .map((line) => JSON.parse(line));
};

export const readBuildManifest = (): Record<string, unknown> =>
  JSON.parse(readFileSync(join(DIST, '.vite', 'manifest.json'), 'utf8'));
