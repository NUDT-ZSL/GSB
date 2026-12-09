import { expect, test } from '@playwright/test';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { DIST } from './fixtures';

const walk = (dir: string): string[] => {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    if (entry === '.request-log.ndjson') continue;
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...walk(full));
    else out.push(full);
  }
  return out;
};

test('构建产物零 sourcemap、零开发期信息暴露', () => {
  const files = walk(DIST);
  const mapFiles = files.filter((f) => f.endsWith('.map'));
  expect(mapFiles, `发现 sourcemap: ${mapFiles.join(', ')}`).toHaveLength(0);

  const leaks: string[] = [];
  for (const file of files) {
    const content = readFileSync(file, 'utf8');
    if (/\/\/[#@]\s*sourceMappingURL=/.test(content)) leaks.push(`${file}:sourceMappingURL`);
    if (/\/\*.*vitest|__vite_ping|import\.meta\.hot|vite\/client|@vitejs\/react-refresh/i.test(content)) leaks.push(`${file}:dev-runtime`);
    if (/\.(?:test|spec)\.[jt]s|tests?\/e2e|playwright/.test(content)) leaks.push(`${file}:test-reference`);
  }
  expect(leaks, `开发期信息暴露: ${leaks.join('; ')}`).toHaveLength(0);
});

test('manifest 中不含映射字段且构建指纹可核对', () => {
  const manifest = JSON.parse(readFileSync(join(DIST, '.vite', 'manifest.json'), 'utf8')) as Record<string, { file: string; src?: string }>;
  for (const chunk of Object.values(manifest)) {
    expect(chunk.file.endsWith('.map')).toBe(false);
  }
  const auditJs = Object.values(manifest).find((c) => c.src?.endsWith('audit.html') || c.file.includes('audit'));
  expect(auditJs).toBeTruthy();
});
