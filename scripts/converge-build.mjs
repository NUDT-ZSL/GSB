import { existsSync, readdirSync, rmSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadClueList, scanPath } from './clue-scan.mjs';
import { inlineBuildArtifacts } from './inline-dist.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const distRoot = join(root, 'dist');
const cluePath = join(root, 'data', 'debug-clue-list.json');
const reportPath = join(root, 'artifacts', 'build-convergence.json');

function removeDebugArtifacts(directory) {
  const removed = [];
  if (!existsSync(directory)) return removed;
  const entries = readdirSync(directory, { withFileTypes: true });
  for (const entry of entries) {
    const absolute = join(directory, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === 'debug' || entry.name === 'debug-maps') {
        rmSync(absolute, { recursive: true, force: true });
        removed.push(relativeFromRoot(root, absolute));
      } else {
        removed.push(...removeDebugArtifacts(absolute));
      }
    } else {
      const lower = entry.name.toLowerCase();
      if (lower.endsWith('.map') || lower.includes('debug-target-catalog') || lower.includes('debug-instrument-config') || lower.startsWith('debug-')) {
        rmSync(absolute, { force: true });
        removed.push(relativeFromRoot(root, absolute));
      }
    }
  }
  return removed;
}

function relativeFromRoot(base, path) {
  return path.startsWith(base + '/') ? path.slice(base.length + 1) : path;
}

function main() {
  if (!existsSync(distRoot)) {
    throw new Error(`dist does not exist; run vite build first: ${distRoot}`);
  }
  mkdirSync(dirname(reportPath), { recursive: true });
  const removed = removeDebugArtifacts(distRoot);
  const inlined = inlineBuildArtifacts(distRoot);
  const clues = loadClueList(cluePath);
  const scan = scanPath(distRoot, clues);
  const report = {
    generatedAt: new Date().toISOString(),
    root: distRoot,
    clueList: 'data/debug-clue-list.json',
    clueCount: clues.clues.length,
    removedDebugArtifacts: removed,
    inlinedAssets: inlined.inlinedAssets,
    contentSecurityPolicy: inlined.csp,
    scannedFiles: scan.scannedFiles,
    scannedBytes: scan.scannedBytes,
    clueHitCount: scan.hitCount,
    hits: scan.hits,
    pass: scan.hitCount === 0,
  };
  writeFileSync(reportPath, `${JSON.stringify(report, null, 2)}\n`, 'utf8');
  console.log(
    `Build convergence: ${scan.hitCount} clue hits, ${scan.scannedFiles} files, ${scan.scannedBytes} bytes, removed ${removed.length} debug artifacts`,
  );
  if (!report.pass) {
    console.error(JSON.stringify(scan.hits, null, 2));
    process.exitCode = 1;
  }
}

main();
