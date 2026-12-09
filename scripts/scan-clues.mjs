#!/usr/bin/env node
// 独立线索扫描：扫描 dist 产物目录（不启动服务）。
// 完整“产物 + 实际静态响应”扫描由 scripts/acceptance.mjs 在验收流程中执行。
import { resolve, join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { mkdir, writeFile } from 'node:fs/promises';
import { scanDistDirectory } from './lib/clues.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const DIST = join(ROOT, 'dist');
const ARTIFACTS = join(ROOT, 'artifacts');
await mkdir(ARTIFACTS, { recursive: true });

const result = await scanDistDirectory(DIST);
const report = {
  scannedAt: new Date().toISOString(),
  distRoot: DIST,
  fileCount: result.fileCount,
  scanned: result.scanned,
  clueEntryCount: result.findings.length,
  findings: result.findings,
};
await writeFile(join(ARTIFACTS, 'clue-scan-static.json'), JSON.stringify(report, null, 2), 'utf8');

console.log(`[scan-clues] files=${result.fileCount} clueEntries=${result.findings.length}`);
for (const finding of result.findings.slice(0, 50)) {
  console.log(`  [${finding.kind}] ${finding.ruleId} ${finding.target} :: ${finding.matched}`);
}
process.exit(result.findings.length === 0 ? 0 : 1);
