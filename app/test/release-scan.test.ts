import { describe, expect, it } from 'vitest';
import { mkdtempSync, mkdirSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { scanReleaseArtifacts } from '../src/engine/release-scan';

describe('要求 3：对外产物内部声明零可取得', () => {
  it('干净产物命中数为零且保留合法排版声明', () => {
    const dir = mkdtempSync(join(tmpdir(), 'wb-clean-'));
    mkdirSync(join(dir, 'assets'), { recursive: true });
    writeFileSync(join(dir, 'index.html'), '<html><body>例题正文</body></html>');
    writeFileSync(
      join(dir, 'assets', 'workbook-attribution.css'),
      '[data-wb-id="e12"] { font-size: 15px; padding-left: 0px; }',
    );
    writeFileSync(join(dir, 'assets', 'main.js'), 'const x = 1;');

    const result = scanReleaseArtifacts(dir);
    expect(result.namesChecked).toBeGreaterThan(0);
    expect(result.hitCount).toBe(0);
    expect(result.legalDeclarationsRetained.length).toBeGreaterThan(0);
  });

  it('含内部名称的产物逐条命中并给出文件与范围', () => {
    const dir = mkdtempSync(join(tmpdir(), 'wb-dirty-'));
    writeFileSync(
      join(dir, 'leak.css'),
      '.x { color: var(--wb-internal-ink-palette); } .y { outline: var(--wb-debug-outline); }',
    );

    const result = scanReleaseArtifacts(dir);
    expect(result.hitCount).toBeGreaterThanOrEqual(2);
    expect(result.hits.every((hit) => hit.file === 'leak.css')).toBe(true);
    expect(result.hits.every((hit) => hit.scope.length > 0)).toBe(true);
  });
});
