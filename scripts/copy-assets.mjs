import { cp, mkdir, access } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');
const DIST_WEB = join(ROOT, 'dist', 'web');

async function copyIfExists(from, to) {
  if (!existsSync(from)) {
    console.log(`[copy-assets] skip missing ${from}`);
    return;
  }
  await mkdir(dirname(to), { recursive: true });
  await cp(from, to, { recursive: true });
  console.log(`[copy-assets] ${from.replace(ROOT + '/', '')} -> ${to.replace(ROOT + '/', '')}`);
}

await mkdir(DIST_WEB, { recursive: true });
await copyIfExists(join(ROOT, 'web'), DIST_WEB);
await copyIfExists(join(ROOT, 'data'), join(DIST_WEB, 'data'));
await copyIfExists(join(ROOT, 'data-scale4'), join(DIST_WEB, 'data-scale4'));
await access(DIST_WEB).then(() => console.log('[copy-assets] done'));
