import { spawnSync } from 'node:child_process';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const node = process.execPath;
const localBin = (rel) => join(root, 'node_modules', rel);

function run(label, args) {
  console.log(`[smoke] ${label}: ${node} ${args.join(' ')}`);
  const result = spawnSync(node, args, {
    cwd: root,
    stdio: 'inherit',
    env: process.env,
  });
  if (result.status !== 0) {
    console.error(`[smoke] ${label} failed with status ${result.status ?? 'unknown'}`);
    process.exit(result.status ?? 1);
  }
}

run('generate corpus', [localBin('tsx/dist/cli.mjs'), 'scripts/generate-corpus.ts']);
run('typecheck', [localBin('typescript/bin/tsc'), '--noEmit']);
run('vite build', [localBin('vite/bin/vite.js'), 'build']);
run('acceptance', [localBin('tsx/dist/cli.mjs'), 'scripts/acceptance.ts', ...process.argv.slice(2)]);
