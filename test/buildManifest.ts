import { createHash } from 'node:crypto';
import { createReadStream, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

function walk(dir: string): string[] {
  const results: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) {
      results.push(...walk(full));
    } else {
      results.push(full);
    }
  }
  return results;
}

function sha256File(path: string): Promise<string> {
  return new Promise((resolvePromise, rejectPromise) => {
    const hash = createHash('sha256');
    const stream = createReadStream(path);
    stream.on('error', rejectPromise);
    stream.on('data', (chunk) => hash.update(chunk));
    stream.on('end', () => resolvePromise(hash.digest('hex')));
  });
}

function sha256Bytes(data: Buffer | string): string {
  return createHash('sha256').update(data).digest('hex');
}

export interface BuildManifest {
  buildId: string;
  createdAt: string;
  distDir: string;
  assets: Array<{ path: string; sha256: string; bytes: number }>;
  sourceFiles: Array<{ path: string; sha256: string }>;
  corpus: Array<{ path: string; sha256: string; fragments: number }>;
  viteManifest: unknown;
}

export async function writeBuildManifest(rootDir: string): Promise<BuildManifest> {
  const distDir = join(rootDir, 'dist');
  const srcDir = join(rootDir, 'src');
  const dataDir = join(rootDir, 'data');

  const assets = [];
  for (const file of walk(distDir)) {
    assets.push({
      path: file.replace(rootDir + '/', ''),
      sha256: await sha256File(file),
      bytes: statSync(file).size,
    });
  }
  assets.sort((a, b) => a.path.localeCompare(b.path));

  const sourceFiles = [];
  for (const file of walk(srcDir)) {
    sourceFiles.push({
      path: file.replace(rootDir + '/', ''),
      sha256: sha256Bytes(readFileSync(file)),
    });
  }
  sourceFiles.sort((a, b) => a.path.localeCompare(b.path));

  const corpus = [];
  for (const name of ['corpus-base.json', 'corpus-triple.json']) {
    const file = join(dataDir, name);
    const bytes = readFileSync(file);
    corpus.push({
      path: `data/${name}`,
      sha256: sha256Bytes(bytes),
      fragments: JSON.parse(bytes.toString()).fragments.length,
    });
  }

  const viteManifestPath = join(distDir, '.vite/manifest.json');
  const viteManifest = JSON.parse(readFileSync(viteManifestPath, 'utf-8'));
  const buildId = sha256Bytes(JSON.stringify({ assets, sourceFiles, corpus })).slice(0, 16);

  const manifest: BuildManifest = {
    buildId,
    createdAt: new Date().toISOString(),
    distDir: 'dist',
    assets,
    sourceFiles,
    corpus,
    viteManifest,
  };
  writeFileSync(join(rootDir, 'data/build-manifest.json'), JSON.stringify(manifest, null, 2));
  return manifest;
}
