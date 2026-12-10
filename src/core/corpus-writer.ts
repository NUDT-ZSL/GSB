import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { createStandardCorpora, type CorpusCase } from './corpus-generator.js';

export async function writeCorpusCase(corpusCase: CorpusCase, rootDirectory: string): Promise<string> {
  const caseDirectory = path.resolve(rootDirectory, corpusCase.directoryName);
  await mkdir(caseDirectory, { recursive: true });
  for (const file of corpusCase.files) {
    const target = path.resolve(caseDirectory, file.relativePath);
    if (!target.startsWith(`${caseDirectory}${path.sep}`)) {
      throw new Error(`拒绝越界语料路径: ${file.relativePath}`);
    }
    await mkdir(path.dirname(target), { recursive: true });
    await writeFile(target, file.bytes);
  }
  const manifestPath = path.join(caseDirectory, 'manifest.json');
  await writeFile(manifestPath, `${JSON.stringify(corpusCase.manifest, null, 2)}\n`, 'utf8');
  return manifestPath;
}

export async function writeStandardCorpora(rootDirectory: string): Promise<Array<{ key: string; manifestPath: string }>> {
  const cases = createStandardCorpora();
  return Promise.all(cases.map(async (corpusCase) => ({
    key: corpusCase.key,
    manifestPath: await writeCorpusCase(corpusCase, rootDirectory),
  })));
}
