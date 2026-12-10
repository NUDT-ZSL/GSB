import { createHash } from 'node:crypto';
import { cpSync, readdirSync, readFileSync, rmSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptDir = dirname(fileURLToPath(import.meta.url));
const root = join(scriptDir, '..');
const version = process.argv[2] ?? 'v1';
const targetOption = process.argv.find((argument) => argument.startsWith('--target='));
const targetName = targetOption?.slice('--target='.length) ?? 'dist';

if (!['v1', 'v2'].includes(version)) {
  console.error('Usage: node scripts/switch-legend.mjs <v1|v2> [--target=dist|public]');
  process.exit(2);
}

const source = join(root, 'resources', `legend-${version}`);
const destination = targetName === 'public' ? join(root, 'public', 'legend') : join(root, targetName, 'legend');

rmSync(destination, { recursive: true, force: true });
cpSync(source, destination, { recursive: true });

function listFiles(directory, prefix = '') {
  const entries = readdirSync(directory, { withFileTypes: true });
  return entries.flatMap((entry) => {
    const relative = prefix ? `${prefix}/${entry.name}` : entry.name;
    const absolute = join(directory, entry.name);
    return entry.isDirectory() ? listFiles(absolute, relative) : [{ relative, absolute, size: statSync(absolute).size }];
  });
}

const files = listFiles(destination);
for (const file of files) {
  const hash = createHash('sha256').update(readFileSync(file.absolute)).digest('hex').slice(0, 12);
  console.log(`[switch-legend] ${version} ${file.relative} ${file.size}B sha256:${hash}`);
}
console.log(`[switch-legend] ${version} installed at ${destination}`);
