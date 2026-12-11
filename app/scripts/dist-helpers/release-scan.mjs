import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

// 与 src/corpus/internal-names.ts 保持同一份事实；脚本运行在构建产物之外，
// 直接内联名称清单避免引入 TS 转译链路。
const DESIGN_TOKENS = [
  '--wb-internal-spacing-scale',
  '--wb-internal-ink-palette',
  '--wb-internal-accent-secret',
  '--wb-internal-rhythm',
  '--wb-internal-grid-gutter',
];
const DEBUG_FLAGS = [
  '--wb-debug-outline',
  '--wb-degg-source-trace',
  '--wb-debug-force-condensed',
  '--wb-debug-dump-cascade',
];
const ALL_INTERNAL_NAMES = [...DESIGN_TOKENS, ...DEBUG_FLAGS];

const TEXT_EXTENSIONS = new Set([
  '.html',
  '.css',
  '.js',
  '.mjs',
  '.json',
  '.map',
  '.svg',
  '.txt',
]);

function listTextFiles(rootDir) {
  const files = [];
  const walk = (dir) => {
    for (const entry of readdirSync(dir)) {
      const fullPath = join(dir, entry);
      const fileStat = statSync(fullPath);
      if (fileStat.isDirectory()) {
        walk(fullPath);
      } else if (TEXT_EXTENSIONS.has(fullPath.slice(fullPath.lastIndexOf('.')))) {
        files.push(fullPath);
      }
    }
  };
  walk(rootDir);
  return files.sort();
}

export function scanReleaseArtifacts(rootDir) {
  const files = listTextFiles(rootDir);
  const hits = [];
  const legalDeclarationsRetained = [];

  for (const file of files) {
    const content = readFileSync(file, 'utf8');
    const relativeFile = relative(rootDir, file);

    for (const name of ALL_INTERNAL_NAMES) {
      let cursor = 0;
      while (cursor < content.length) {
        const index = content.indexOf(name, cursor);
        if (index === -1) {
          break;
        }
        const before = content.slice(0, index);
        const line = before.split('\n').length;
        const column = index - before.lastIndexOf('\n');
        const scope = content
          .slice(Math.max(0, index - 24), Math.min(content.length, index + name.length + 24))
          .replace(/\s+/g, ' ')
          .trim();
        hits.push({
          name,
          kind: DESIGN_TOKENS.includes(name) ? 'design-token' : 'debug-flag',
          file: relativeFile,
          scope,
          line,
          column,
        });
        cursor = index + name.length;
      }
    }

    if (file.endsWith('.css') && /(font-size|line-height|padding-left)\s*:/.test(content)) {
      const match = content.match(/[^{}]*\{[^{}]*(font-size|line-height|padding-left)[^{}]*\}/);
      legalDeclarationsRetained.push({
        file: relativeFile,
        sample: (match?.[0] ?? content.slice(0, 80)).replace(/\s+/g, ' ').trim(),
      });
    }
  }

  return {
    scannedAt: new Date().toISOString(),
    scannedFiles: files.map((file) => relative(rootDir, file)),
    namesChecked: ALL_INTERNAL_NAMES.length,
    hitCount: hits.length,
    hits,
    legalDeclarationsRetained,
  };
}
