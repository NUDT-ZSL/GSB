import { cpSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..');
mkdirSync(resolve(root, 'dist'), { recursive: true });
cpSync(resolve(root, 'public'), resolve(root, 'dist'), { recursive: true });
console.log('[copy-static] public -> dist');
