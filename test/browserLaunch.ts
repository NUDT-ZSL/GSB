import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { existsSync } from 'node:fs';
import { chromium, type Browser } from 'playwright';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(__dirname, '..');
const BUNDLED_LIB_DIR = resolve(
  ROOT,
  'runtime/chromium-libs/usr/lib/x86_64-linux-gnu',
);

/**
 * 在无 root 权限的受限环境下，把随工程交付的 NSS/NSPR 运行库注入
 * LD_LIBRARY_PATH，使 Playwright 下载的真实 Chromium 可直接启动。
 */
export async function launchAuditBrowser(): Promise<Browser> {
  const env = { ...process.env };
  if (existsSync(BUNDLED_LIB_DIR)) {
    const existing = env.LD_LIBRARY_PATH ? `${env.LD_LIBRARY_PATH}:` : '';
    env.LD_LIBRARY_PATH = `${BUNDLED_LIB_DIR}:${existing}`;
  }
  return chromium.launch({
    headless: true,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-extensions'],
    env,
  });
}
