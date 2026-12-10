// 将完整 Noto Sans SC 子集化为应用实际用到的字符，输出 woff2 到 public/fonts。
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const sourceCandidates = [
  process.env.NOTO_FONT_PATH,
  join(process.env.HOME ?? '', '.local', 'share', 'fonts', 'NotoSansSC.ttf'),
  '/home/liang/.feedback/runtime-home/85c6775406aedd52f5dfc92ff3ab0a1869a80b6021eaf7fe51aa03b8f44a10b1/.fonts/NotoSansSC.ttf',
].filter(Boolean);
const source = sourceCandidates.find((candidate) => existsSync(candidate));
if (!source) {
  console.warn('Noto Sans SC source not found; skipping embedded font (system fallback will be used).');
  process.exit(0);
}

// 收集应用源码与资料中出现的所有非 ASCII 字符，加上常用标点与 ASCII。
const scanPaths = ['src', 'materials'];
const chars = new Set();
for (const code of Array.from({ length: 128 }, (_, index) => index)) chars.add(String.fromCharCode(code));
const walk = (dir) => {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) walk(full);
    else if (/\.(ts|css|json|html)$/.test(name)) {
      for (const char of readFileSync(full, 'utf8')) if (char.codePointAt(0) > 127) chars.add(char);
    }
  }
};
for (const dir of scanPaths) {
  if (existsSync(join(root, dir))) collectDir(join(root, dir), chars);
}

const outDir = join(root, 'public', 'fonts');
mkdirSync(outDir, { recursive: true });
const outFile = join(outDir, 'NotoSansSC-subset.woff2');
const textFile = join(root, 'node_modules', '.subset-chars.txt');
writeFileSync(textFile, [...chars].join(''));

execFileSync(
  'pyftsubset',
  [
    source,
    `--text-file=${textFile}`,
    `--output-file=${outFile}`,
    '--flavor=woff2',
    '--layout-features=*',
    '--no-hinting',
    '--desubroutinize',
  ],
  { stdio: 'inherit' },
);
console.log(`subset font written: ${outFile} (${chars.size} chars)`);
function collectDir(dir, set) {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) collectDir(full, set);
    else if (/\.(ts|css|json|html)$/.test(name)) {
      for (const char of readFileSync(full, 'utf8')) if (char.codePointAt(0) > 127) set.add(char);
    }
  }
}
