import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';
import { generateCorpusArtifacts } from '../core/corpus-generator.js';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const manifest = generateCorpusArtifacts(root);
console.log(JSON.stringify(manifest, null, 2));
