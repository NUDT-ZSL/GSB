import path from 'node:path';
import { mkdirSync, rmSync } from 'node:fs';
import { writeStandardCorpora } from '../core/corpus-writer.js';

function getOption(name: string): string | undefined {
  const args = process.argv.slice(2);
  const index = args.indexOf(name);
  if (index >= 0 && args[index + 1]) return args[index + 1];
  const inline = args.find((arg) => arg.startsWith(`${name}=`));
  return inline?.slice(name.length + 1);
}

const outputDirectory = path.resolve(getOption('--out') ?? path.join(process.cwd(), 'data', 'corpus'));
rmSync(outputDirectory, { recursive: true, force: true });
mkdirSync(outputDirectory, { recursive: true });
const written = await writeStandardCorpora(outputDirectory);
console.log(JSON.stringify({
  ok: true,
  outputDirectory,
  caseCount: written.length,
  manifests: written,
}, null, 2));
