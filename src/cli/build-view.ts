import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { sha256 } from '../core/corpus-generator.js';
import { projectRoot, readJson } from '../core/io.js';

interface CorpusManifest {
  base: { sheet: string; sha256: string; declarations: number; referenceRecords: number; uncovered: number };
  release: { sheet: string; sha256: string; declarations: number; referenceRecords: number };
}

const root = projectRoot();
const corpusDir = resolve(root, 'corpus');
const webDir = resolve(root, 'web');
const webDataDir = resolve(webDir, 'data');
const webSheetsDir = resolve(webDir, 'sheets');
mkdirSync(webDataDir, { recursive: true });
mkdirSync(webSheetsDir, { recursive: true });

for (const file of ['labels-sparse.json', 'labels-dense.json', 'probes-base.json', 'probes-release.json']) {
  copyFileSync(resolve(corpusDir, 'preview', file), resolve(webDataDir, file));
}

const corpusManifest = readJson<CorpusManifest>(resolve(corpusDir, 'manifest.json'));

function publishSheet(id: 'base' | 'release', meta: CorpusManifest['base'] | CorpusManifest['release'], sheetId: string, version: string, title: string) {
  const sourcePath = resolve(root, meta.sheet);
  const css = readFileSync(sourcePath, 'utf8');
  const actualHash = sha256(css);
  if (actualHash !== meta.sha256) {
    throw new Error(`${id} 样式表哈希不一致：manifest=${meta.sha256} actual=${actualHash}`);
  }
  const cssFileName = `${sheetId}.css`;
  copyFileSync(sourcePath, resolve(webSheetsDir, cssFileName));
  return {
    id,
    sheetId,
    version,
    title,
    css: `sheets/${cssFileName}`,
    sha256: actualHash,
    declarations: meta.declarations,
    labels: {
      sparse: 'data/labels-sparse.json',
      dense: 'data/labels-dense.json',
    },
    probes: `data/probes-${id}.json`,
  };
}

const viewManifest = {
  schema: 'map-label-preview-manifest-v1',
  generatedAt: new Date().toISOString(),
  sheets: [
    publishSheet('base', corpusManifest.base, 'SHEET-MAP-LABELS-RC1', '2026.12.11-rc1', '野外平板待下发版（含全部问题条目）'),
    publishSheet('release', corpusManifest.release, 'SHEET-MAP-LABELS-RELEASE', '2026.12.11-release', '按裁定修订后的下发版'),
  ],
};
writeFileSync(resolve(webDataDir, 'manifest.json'), `${JSON.stringify(viewManifest, null, 2)}\n`, 'utf8');
console.log(`视图构建完成：${viewManifest.sheets.length} 份样式表、稀疏 32 / 密集 1200 注记`);
console.log(`静态目录：${webDir}`);
