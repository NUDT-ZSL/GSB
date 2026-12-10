// 生成 src/generated/build-meta.json：构建标识 + 语料指纹 + git 版本。
// vite.config.ts 在构建时读取它并通过 define 注入，同时由插件发布到 dist/build-meta.json。

import { execSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(__dirname, '..');

function sha256File(relativePath) {
  try {
    return createHash('sha256').update(readFileSync(resolve(ROOT, relativePath))).digest('hex');
  } catch {
    return 'missing';
  }
}

let gitCommit = 'unknown';
try {
  gitCommit = execSync('git rev-parse HEAD', { cwd: ROOT, encoding: 'utf8' }).trim();
} catch {
  gitCommit = 'unknown';
}

const corpus = {
  'annotations.json': sha256File('corpus/annotations.json'),
  'annotations-3x.json': sha256File('corpus/annotations-3x.json'),
};

const shortCommit = gitCommit.slice(0, 12);
const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14);
const buildId = `CNOTE-${shortCommit}-${corpus['annotations.json'].slice(0, 8)}-${stamp}`;

const meta = {
  buildId,
  gitCommit,
  builtAt: new Date().toISOString(),
  generator: 'cnote-verification/1.0.0',
  corpus,
};

const outDir = resolve(ROOT, 'src/generated');
mkdirSync(outDir, { recursive: true });
writeFileSync(resolve(outDir, 'build-meta.json'), `${JSON.stringify(meta, null, 2)}\n`, 'utf8');
console.log(`build-meta written: ${buildId}`);
