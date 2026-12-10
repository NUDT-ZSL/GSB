import { spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const now = new Date();
const stamp = now.toISOString().replace(/[-:T]/g, '').slice(0, 14);
const buildId = `gsb-media-${stamp}-${randomBytes(3).toString('hex')}`;
const env = { ...process.env, GSB_BUILD_ID: buildId };

function run(command, args) {
  const result = spawnSync(command, args, { cwd: root, env, stdio: 'inherit' });
  if (result.status !== 0) {
    process.exit(result.status ?? 1);
  }
}

console.log(`[build-all] buildId=${buildId}`);
run('npm', ['run', 'gen:media']);
run('npm', ['run', 'typecheck']);
run('npm', ['run', 'build:standard']);
run('npm', ['run', 'build:scale']);
run('node', ['scripts/write-build-manifest.mjs']);
console.log(`[build-all] complete ${buildId}`);
