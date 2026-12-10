import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildCorpus } from '../core/corpus-generator.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const corpusDir = resolve(root, 'corpus');
mkdirSync(corpusDir, { recursive: true });

for (const scale of [1, 3] as const) {
  const generated = buildCorpus(scale, scale === 1 ? 20261211 : 20261212);
  const suffix = scale === 1 ? '400' : '1200';
  writeFileSync(resolve(corpusDir, `genealogy-batch-${suffix}.json`), JSON.stringify(generated.batch, null, 2), 'utf8');
  writeFileSync(resolve(corpusDir, `genealogy-reference-${suffix}.json`), JSON.stringify(generated.reference, null, 2), 'utf8');
  writeFileSync(resolve(corpusDir, `genealogy-manifest-${suffix}.json`), JSON.stringify(generated.manifest, null, 2), 'utf8');
  console.log(`generated ${suffix}: total=${generated.manifest.totals.total} legal=${generated.manifest.totals.legal} mutation=${generated.manifest.totals.mutation} duplicateGroups=${generated.manifest.totals.duplicateGroups}`);
}
