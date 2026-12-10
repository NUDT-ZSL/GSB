import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import {
  cpSync,
  existsSync,
  mkdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..');
const DIST = join(ROOT, 'dist');

function run(command, args) {
  execFileSync(command, args, { cwd: ROOT, stdio: 'inherit', env: process.env });
}

function hashFile(path) {
  if (!existsSync(path)) return '';
  return createHash('sha256').update(readFileSync(path)).digest('hex');
}

run(process.execPath, [join(HERE, 'generate-data.mjs')]);

rmSync(DIST, { recursive: true, force: true });
mkdirSync(join(DIST, 'assets'), { recursive: true });

const tscBin = join(ROOT, 'node_modules', 'typescript', 'bin', 'tsc');
if (!existsSync(tscBin)) {
  console.error('TypeScript is not installed. Run `npm install` first.');
  process.exit(1);
}
run(process.execPath, [tscBin, '-p', join(ROOT, 'tsconfig.json')]);

cpSync(join(ROOT, 'web', 'index.html'), join(DIST, 'index.html'));
cpSync(join(ROOT, 'web', 'styles.css'), join(DIST, 'assets', 'styles.css'));
cpSync(join(ROOT, 'data'), join(DIST, 'data'), { recursive: true });

const sourceFingerprint = createHash('sha256')
  .update(hashFile(join(ROOT, 'src', 'app.ts')))
  .update(hashFile(join(ROOT, 'src', 'types.ts')))
  .update(hashFile(join(ROOT, 'web', 'index.html')))
  .update(hashFile(join(ROOT, 'web', 'styles.css')))
  .update(hashFile(join(ROOT, 'data', 'ledger', 'manifest.json')))
  .digest('hex');
const buildId = `DWB-${sourceFingerprint.slice(0, 12)}`;

const manifest = JSON.parse(readFileSync(join(ROOT, 'data', 'ledger', 'manifest.json'), 'utf8'));
const buildInfo = {
  buildId,
  builtAt: new Date().toISOString(),
  node: process.version,
  sourceFingerprint,
  entry: '/assets/app.js',
  stylesheet: '/assets/styles.css',
  datasets: manifest.datasets.map((dataset) => ({
    id: dataset.id,
    count: dataset.count,
    indexBytes: dataset.indexBytes,
  })),
};
writeFileSync(join(DIST, 'build-info.json'), `${JSON.stringify(buildInfo, null, 2)}\n`, 'utf8');
console.log(`[build] ${buildId} -> ${DIST}`);
