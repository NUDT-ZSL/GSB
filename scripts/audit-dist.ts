import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const dist = resolve(root, 'dist');
const artifacts = resolve(root, 'artifacts');
mkdirSync(artifacts, { recursive: true });

if (!existsSync(dist)) {
  throw new Error('dist 不存在，请先运行 npm run build');
}

const files: string[] = [];
const stack = [dist];
while (stack.length > 0) {
  const current = stack.pop()!;
  for (const entry of readdirSync(current, { withFileTypes: true })) {
    const path = join(current, entry.name);
    if (entry.isDirectory()) stack.push(path);
    else files.push(path);
  }
}

const sourceMaps = files.filter((file) => file.endsWith('.map'));
const mappingReferences: Array<{ file: string; token: string }> = [];
const internalLeaks: Array<{ file: string; token: string; offset: number }> = [];

const BANNED_TOKENS = [
  'sourceMappingURL=',
  'sourceMap',
  'webpack://',
  'node_modules/',
  'data/oracle',
  'src/core/',
  'src/app.ts',
  'scripts/generate-corpus',
  'scripts/corpus-content',
  'sanitize.ts',
  'tokenizer.ts',
  'adjudicate.ts',
  'security.ts',
  'entities.ts',
  'oracle-file',
  'fragments-base.oracle',
  'fragments-triple.oracle',
  '"expected":',
  '"verdict":',
];

for (const file of files) {
  if (!/\.(?:js|css|html|json|svg|txt)$/.test(file)) continue;
  const content = readFileSync(file, 'utf8');
  const relative = file.slice(dist.length + 1);
  for (const token of BANNED_TOKENS) {
    const offset = content.indexOf(token);
    if (offset >= 0) {
      if (token === 'sourceMappingURL=' || token === 'sourceMap') {
        mappingReferences.push({ file: relative, token });
      } else {
        internalLeaks.push({ file: relative, token, offset });
      }
    }
  }
}

const report = {
  generatedAt: new Date().toISOString(),
  distFiles: files.length,
  sourceMaps: sourceMaps.map((file) => file.slice(dist.length + 1)),
  mappingReferences,
  internalLeaks,
  checks: {
    zeroSourceMaps: sourceMaps.length === 0,
    zeroMappingReferences: mappingReferences.length === 0,
    zeroInternalLeaks: internalLeaks.length === 0,
  },
};

writeFileSync(resolve(artifacts, 'dist-audit.json'), `${JSON.stringify(report, null, 2)}\n`, 'utf8');
console.log(`[audit:dist] files=${files.length} maps=${sourceMaps.length} mappingRefs=${mappingReferences.length} internalLeaks=${internalLeaks.length}`);
if (internalLeaks.length > 0) {
  console.log(JSON.stringify(internalLeaks.slice(0, 8), null, 2));
}
if (!report.checks.zeroSourceMaps || !report.checks.zeroMappingReferences || !report.checks.zeroInternalLeaks) {
  throw new Error('公开产物存在内部映射线索');
}
