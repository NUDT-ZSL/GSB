import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export const CHROMIUM_EXECUTABLE =
  process.env.CHROMIUM_PATH ||
  '/home/liang/.cache/ms-playwright/chromium-1259/chrome-linux64/chrome';

export const BROWSER_LD_LIBRARY_PATH =
  process.env.GSB_BROWSER_LIB ||
  '/home/liang/.cache/gsb-browser-libs/usr/lib/x86_64-linux-gnu';

export const ACCEPTANCE_PORT = Number(process.env.STUDIO_ACCEPTANCE_PORT || 43219);
export const E2E_PORT = 43210;

export const CHROME_LAUNCH_ARGS = [
  '--no-sandbox',
  '--disable-dev-shm-usage',
  '--disable-gpu',
];

function ensureFontConfig(): string | undefined {
  const cjkDirs = [
    '/home/liang/.cache/gsb-cjk-fonts',
    '/home/liang/.local/share/fonts',
    '/usr/local/share/fonts',
    '/usr/share/fonts/opentype/noto',
    '/usr/share/fonts/truetype',
  ].filter((dir) => existsSync(dir));
  if (cjkDirs.length === 0) return undefined;
  const confDir = join(tmpdir(), 'comic-studio-fontconfig');
  mkdirSync(confDir, { recursive: true });
  const confPath = join(confDir, 'fonts.conf');
  const dirLines = cjkDirs.map((dir) => `  <dir>${dir}</dir>`).join('\n');
  writeFileSync(
    confPath,
    `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <include>/etc/fonts/fonts.conf</include>
${dirLines}
  <match target="pattern">
    <test name="family"><string>sans-serif</string></test>
    <edit name="family" mode="prepend" binding="strong"><string>Noto Sans CJK SC</string></edit>
  </match>
</fontconfig>
`,
    'utf8',
  );
  return confPath;
}

const FONT_CONFIG_FILE = ensureFontConfig();

export function browserLaunchEnv(): NodeJS.ProcessEnv {
  return {
    ...process.env,
    LD_LIBRARY_PATH: BROWSER_LD_LIBRARY_PATH,
    ...(FONT_CONFIG_FILE ? { FONTCONFIG_FILE: FONT_CONFIG_FILE } : {}),
    HTTP_PROXY: '',
    HTTPS_PROXY: '',
    http_proxy: '',
    https_proxy: '',
    NO_PROXY: '127.0.0.1,localhost',
    no_proxy: '127.0.0.1,localhost',
  };
}
