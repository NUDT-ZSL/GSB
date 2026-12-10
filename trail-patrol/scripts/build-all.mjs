import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { generateScale } from './generate-data.mjs';
import { generateMapArt } from './generate-map-art.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const EVIDENCE_DIR = path.resolve(ROOT, '..', 'artifacts', 'trail');
const CONFIGS = [
  { key: 'lite', condition: 'lite', scale: 1, outDir: 'dist-lite', label: '精简导出' },
  { key: 'full', condition: 'full', scale: 1, outDir: 'dist-full', label: '完整导出' },
  { key: 'lite-3x', condition: 'lite', scale: 3, outDir: 'dist-lite-3x', label: '精简导出·三倍数据' },
  { key: 'full-3x', condition: 'full', scale: 3, outDir: 'dist-full-3x', label: '完整导出·三倍数据' },
];

function sha256File(file) {
  return createHash('sha256').update(readFileSync(file)).digest('hex');
}

function hashTree(directory, { include = () => true } = {}) {
  if (!existsSync(directory)) return createHash('sha256').update('missing').digest('hex');
  const hash = createHash('sha256');
  const walk = (current) => {
    for (const entry of readdirSync(current, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
      const absolute = path.join(current, entry.name);
      const relative = path.relative(directory, absolute);
      if (entry.isDirectory()) walk(absolute);
      else if (include(relative)) {
        hash.update(relative).update(sha256File(absolute));
      }
    }
  };
  walk(directory);
  return hash.digest('hex');
}

function sourceFingerprint(scale) {
  const hash = createHash('sha256');
  const files = [
    'package.json',
    'package-lock.json',
    'tsconfig.json',
    'vite.config.ts',
    'index.html',
    'src/App.tsx',
    'src/main.tsx',
    'src/styles.css',
    'src/global.d.ts',
    ...readdirSync(path.join(ROOT, 'src/components')).map((name) => `src/components/${name}`),
    ...readdirSync(path.join(ROOT, 'src/lib')).map((name) => `src/lib/${name}`),
    ...readdirSync(path.join(ROOT, 'src/data')).filter((name) => name.endsWith('.json')).map((name) => `src/data/${name}`),
    'public/sw.js',
    'public/map/terrain-full.svg',
  ];
  for (const relative of files.sort()) {
    const absolute = path.join(ROOT, relative);
    if (existsSync(absolute)) hash.update(relative).update(sha256File(absolute));
  }
  hash.update(`scale:${scale}`);
  return hash.digest('hex');
}

function writeSwManifest(outAbsolute, condition) {
  const indexHtml = readFileSync(path.join(outAbsolute, 'index.html'), 'utf8');
  const urls = ['./index.html'];
  const assetMatches = [...indexHtml.matchAll(/(?:src|href)="(\.\/assets\/[^"]+)"/g)].map((match) => match[1]);
  urls.push(...assetMatches);
  const assetsDir = path.join(outAbsolute, 'assets');
  if (existsSync(assetsDir)) {
    for (const name of readdirSync(assetsDir).filter((file) => file.endsWith('.css'))) {
      const url = `./assets/${name}`;
      if (!urls.includes(url)) urls.push(url);
    }
  }
  if (condition === 'full') {
    const mapDir = path.join(outAbsolute, 'map');
    if (existsSync(mapDir)) {
      for (const name of readdirSync(mapDir)) urls.push(`./map/${name}`);
    }
  }
  writeFileSync(path.join(outAbsolute, 'sw-manifest.json'), `${JSON.stringify({ version: 1, urls: [...new Set(urls)] }, null, 2)}\n`);
}

function hashDist(outAbsolute) {
  const files = [];
  const walk = (current, prefix = '') => {
    for (const entry of readdirSync(current, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
      const relative = path.join(prefix, entry.name).split(path.sep).join('/');
      const absolute = path.join(current, entry.name);
      if (entry.isDirectory()) walk(absolute, relative);
      else if (entry.name !== 'build-info.json') files.push({ path: relative, bytes: readFileSync(absolute).length, sha256: sha256File(absolute) });
    }
  };
  walk(outAbsolute);
  const fingerprint = createHash('sha256');
  for (const file of files.sort((a, b) => a.path.localeCompare(b.path))) fingerprint.update(file.path).update(file.sha256);
  return { files, fingerprint: fingerprint.digest('hex'), totalBytes: files.reduce((sum, file) => sum + file.bytes, 0) };
}

function runVite(config, buildId, fingerprint) {
  const viteBin = path.join(ROOT, 'node_modules', '.bin', 'vite');
  const result = spawnSync(viteBin, ['build', '--mode', config.condition, '--outDir', config.outDir, '--emptyOutDir'], {
    cwd: ROOT,
    stdio: 'inherit',
    env: {
      ...process.env,
      VITE_EXPORT: config.condition,
      VITE_DATA_SCALE: String(config.scale),
      BUILD_ID: buildId,
      SOURCE_FINGERPRINT: fingerprint,
      NODE_ENV: 'production',
    },
  });
  if (result.status !== 0) throw new Error(`Vite build failed for ${config.key}: ${result.status ?? result.error?.message}`);
}

function main() {
  mkdirSync(EVIDENCE_DIR, { recursive: true });
  generateMapArt();
  const matrix = { generatedAt: new Date().toISOString(), root: ROOT, evidenceDir: EVIDENCE_DIR, builds: [] };
  let currentScale = null;

  for (const config of CONFIGS) {
    if (currentScale !== config.scale) {
      const dataManifest = generateScale(config.scale);
      currentScale = config.scale;
      matrix.dataManifests = matrix.dataManifests ?? {};
      matrix.dataManifests[String(config.scale)] = dataManifest;
    }
    const fingerprint = sourceFingerprint(config.scale);
    const buildId = `TRAIL-${config.condition.toUpperCase()}-S${config.scale}-${fingerprint.slice(0, 12)}`;
    const outAbsolute = path.join(ROOT, config.outDir);
    rmSync(outAbsolute, { recursive: true, force: true });
    runVite(config, buildId, fingerprint);
    if (config.condition === 'lite') {
      const liteTerrain = path.join(outAbsolute, 'map', 'terrain-full.svg');
      rmSync(liteTerrain, { force: true });
      const mapDir = path.join(outAbsolute, 'map');
      if (existsSync(mapDir) && readdirSync(mapDir).length === 0) rmSync(mapDir, { recursive: true, force: true });
    }
    writeSwManifest(outAbsolute, config.condition);
    const dist = hashDist(outAbsolute);
    const buildInfo = {
      buildId,
      key: config.key,
      condition: config.condition,
      conditionLabel: config.label,
      scale: config.scale,
      sourceFingerprint: fingerprint,
      artifactFingerprint: dist.fingerprint,
      builtAt: new Date().toISOString(),
      outDir: config.outDir,
      absoluteOutDir: outAbsolute,
      mountPrefix: `/${config.key}/`,
      totalBytes: dist.totalBytes,
      fileCount: dist.files.length,
      files: dist.files,
    };
    writeFileSync(path.join(outAbsolute, 'build-info.json'), `${JSON.stringify(buildInfo, null, 2)}\n`);
    matrix.builds.push(buildInfo);
    console.log(`[build] ${config.key} -> ${config.outDir} ${buildId} files=${dist.files.length} bytes=${dist.totalBytes}`);
  }

  generateScale(1);
  writeFileSync(path.join(EVIDENCE_DIR, 'build-matrix.json'), `${JSON.stringify(matrix, null, 2)}\n`);
  writeFileSync(path.join(ROOT, 'reports', 'build-matrix.json'), `${JSON.stringify(matrix, null, 2)}\n`);
  console.log(`[build] matrix written: ${path.join(EVIDENCE_DIR, 'build-matrix.json')}`);
}

main();
