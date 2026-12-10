import { createHash } from 'node:crypto';
import { existsSync, readFileSync, readdirSync, statSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const buildId = process.env.GSB_BUILD_ID || `gsb-media-local-${new Date().toISOString().replace(/[-:T.Z]/g, '').slice(0, 14)}`;
const builtAt = new Date().toISOString();

function sha256Buffer(buffer) {
  return createHash('sha256').update(buffer).digest('hex');
}

function walk(directory) {
  if (!existsSync(directory)) return [];
  const files = [];
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) files.push(...walk(path));
    else files.push(path);
  }
  return files;
}

function gitHead() {
  try {
    return readFileSync(join(root, '.git/HEAD'), 'utf8').trim();
  } catch {
    return 'working-tree';
  }
}

const workspaceRecordPath = join(root, 'artifacts/workspace.json');
const workspace = existsSync(workspaceRecordPath) ? JSON.parse(readFileSync(workspaceRecordPath, 'utf8')) : {};
const corpus = JSON.parse(readFileSync(join(root, 'public/data/media-corpus.json'), 'utf8'));

const profiles = ['standard', 'scale'].map((profile) => {
  const distRoot = join(root, `dist-${profile}`);
  const allFiles = walk(distRoot).filter((file) => !file.endsWith('build-manifest.json'));
  const distFiles = allFiles.map((file) => {
    const buffer = readFileSync(file);
    return {
      path: relative(distRoot, file).split('/').join('/'),
      bytes: buffer.length,
      sha256: sha256Buffer(buffer),
    };
  }).sort((a, b) => a.path.localeCompare(b.path));
  const distTotalBytes = distFiles.reduce((sum, file) => sum + file.bytes, 0);
  const profileCorpus = corpus[profile];
  const mediaFiles = profileCorpus.exhibits.flatMap((exhibit) => exhibit.resolutions.map((resolution) => {
    const relativePath = resolution.src;
    const file = join(distRoot, relativePath);
    const buffer = readFileSync(file);
    return { path: relativePath, bytes: buffer.length, sha256: sha256Buffer(buffer) };
  }));
  const mediaFingerprint = sha256Buffer(mediaFiles.map((file) => `${file.path}:${file.sha256}`).join('\n'));
  const indexHtml = readFileSync(join(distRoot, 'index.html'), 'utf8');
  const entryAssets = Array.from(indexHtml.matchAll(/(?:src|href)="\.\/(assets\/[^"]+)"/g)).map((match) => {
    const path = match[1];
    const file = distFiles.find((item) => item.path === path);
    return { path, bytes: file?.bytes ?? 0, sha256: file?.sha256 ?? '' };
  });
  const manifest = {
    schema: 'gsb-build-identity/v2',
    buildId,
    builtAt,
    profile,
    projectRoot: root,
    gitHead: workspace.sha || gitHead(),
    workspaceSha: workspace.sha || '',
    gitDirty: true,
    toolVersions: {
      node: process.version,
      npm: process.env.npm_version || '',
      vite: '5.4.21',
      react: '18.3.1',
      typescript: '5.6.3',
      playwrightCore: '1.65.2',
      chromiumExpected: '/home/liang/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
    },
    distFileCount: distFiles.length + 1,
    distTotalBytes: distTotalBytes,
    entryAssets,
    corpus: {
      profile,
      batchId: profileCorpus.batchId,
      mediaCount: profileCorpus.mediaCount,
      corpusFingerprint: profileCorpus.fingerprint,
      mediaFingerprint,
      files: mediaFiles,
    },
    distFiles,
  };
  writeFileSync(join(distRoot, 'build-manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`);
  return manifest;
});

mkdirSync(join(root, 'artifacts'), { recursive: true });
const aggregate = { schema: 'gsb-build-identity-batch/v2', buildId, builtAt, profiles };
writeFileSync(join(root, 'artifacts/build-manifests.json'), `${JSON.stringify(aggregate, null, 2)}\n`);
writeFileSync(join(root, 'artifacts/build-manifest.json'), `${JSON.stringify(profiles[0], null, 2)}\n`);
console.log(JSON.stringify({ buildId, profiles: profiles.map((profile) => ({ profile: profile.profile, files: profile.distFileCount, bytes: profile.distTotalBytes, corpusFingerprint: profile.corpus.corpusFingerprint })) }, null, 2));
