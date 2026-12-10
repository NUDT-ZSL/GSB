// 在无 root 权限的环境中启动 Playwright 自带的真实 Chromium（缓存 revision 1255 = Chrome 159）。
// 随工程交付 runtime/chromium-libs（NSS/NSPR 等），并回退到本机预置目录。

import { existsSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(__dirname, '..');
const BUNDLED_LIB_DIR = resolve(ROOT, 'runtime/chromium-libs/usr/lib/x86_64-linux-gnu');
const MACHINE_LIB_DIR = '/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu';

export function browserEnv() {
  const env = { ...process.env };
  const candidates = [BUNDLED_LIB_DIR, MACHINE_LIB_DIR];
  const libDir = candidates.find((dir) => existsSync(resolve(dir, 'libnss3.so')));
  if (libDir) {
    env.LD_LIBRARY_PATH = `${libDir}${env.LD_LIBRARY_PATH ? `:${env.LD_LIBRARY_PATH}` : ''}`;
  }
  // 本容器的 CJK 字体装在真实用户家目录的 .local/share/fonts，
  // 而代理运行时把 HOME 重定向到了 per-agent runtime-home；显式指定 XDG_DATA_HOME
  // 让 fontconfig/Chromium 能找到 Noto Sans SC / 文泉驿，避免截图与人工查看出现豆腐块。
  const cjkFontDir = '/home/liang/.local/share/fonts';
  if (existsSync(cjkFontDir)) {
    env.XDG_DATA_HOME = '/home/liang/.local/share';
  }
  return env;
}

const DEFAULT_ARGS = [
  '--no-sandbox',
  '--disable-dev-shm-usage',
  '--disable-extensions',
  '--disable-background-networking',
  '--disable-sync',
  '--mute-audio',
];

export async function launchAuditBrowser(options = {}) {
  const { args: extraArgs = [], ...rest } = options;
  return chromium.launch({
    headless: true,
    args: [...DEFAULT_ARGS, ...extraArgs],
    env: browserEnv(),
    ...rest,
  });
}

// 持久化上下文：使用独立 profile 目录（冷缓存 + 内存采样的唯一进程标记）。
export async function launchAuditContext(userDataDir, options = {}) {
  const { args: extraArgs = [], ...rest } = options;
  return chromium.launchPersistentContext(userDataDir, {
    headless: true,
    args: [...DEFAULT_ARGS, ...extraArgs],
    env: browserEnv(),
    ...rest,
  });
}

export function chromiumExecutablePath() {
  const candidates = [
    resolve(process.env.HOME ?? '/home/liang', '.cache/ms-playwright/chromium-1255/chrome-linux64/chrome'),
  ];
  return candidates.find((path) => existsSync(path)) ?? null;
}
