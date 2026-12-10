import { cpSync, mkdirSync, rmSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptDir = dirname(fileURLToPath(import.meta.url));
const root = join(scriptDir, '..');

await import('./generate-assets.mjs');

const profileTarget = join(root, 'public', 'data', 'profiles');
const legendTarget = join(root, 'public', 'legend');

rmSync(profileTarget, { recursive: true, force: true });
mkdirSync(profileTarget, { recursive: true });
cpSync(join(root, 'resources', 'profiles'), profileTarget, { recursive: true });

rmSync(legendTarget, { recursive: true, force: true });
mkdirSync(legendTarget, { recursive: true });
cpSync(join(root, 'resources', 'legend-v1'), legendTarget, { recursive: true });

console.log('[prepare-assets] profiles and legend v1 copied into public/');
