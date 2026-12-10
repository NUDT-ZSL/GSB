import { access, readdir } from 'node:fs/promises';
import path from 'node:path';
import { loadManifestFile, publishManifest } from '../core/publisher.js';

interface ParsedArgs {
  manifest?: string;
  all?: string;
  releaseRoot: string;
  json?: boolean;
}

function parseArgs(argv: string[]): ParsedArgs {
  const get = (name: string): string | undefined => {
    const index = argv.indexOf(name);
    if (index >= 0 && argv[index + 1]) return argv[index + 1];
    const inline = argv.find((arg) => arg.startsWith(`${name}=`));
    return inline?.slice(name.length + 1);
  };
  const positional = argv.find((arg) => !arg.startsWith('--'));
  return {
    manifest: get('--manifest') ?? positional,
    all: get('--all'),
    releaseRoot: path.resolve(get('--release-root') ?? path.join(process.cwd(), 'releases')),
    json: argv.includes('--json'),
  };
}

async function findManifests(directory: string): Promise<string[]> {
  const root = path.resolve(directory);
  const entries = await readdir(root, { withFileTypes: true }).catch(() => []);
  const manifests: string[] = [];
  for (const entry of entries) {
    if (!entry.isDirectory()) continue;
    const candidate = path.join(root, entry.name, 'manifest.json');
    manifests.push(candidate);
  }
  const direct = path.join(root, 'manifest.json');
  try {
    await access(direct);
    manifests.unshift(direct);
  } catch {
    // The directory may only contain generated case subdirectories.
  }
  return manifests;
}

const args = parseArgs(process.argv.slice(2));
const manifestPaths = args.all ? await findManifests(args.all) : args.manifest ? [args.manifest] : [];

if (manifestPaths.length === 0) {
  console.error('用法: publish --manifest <manifest.json> [--release-root releases]');
  console.error('      publish --all <corpus-directory> [--release-root releases]');
  process.exitCode = 2;
} else {
  const results = [];
  let failed = false;
  for (const manifestPath of manifestPaths) {
    try {
      const loaded = await loadManifestFile(manifestPath);
      const result = await publishManifest(loaded, { releaseRoot: args.releaseRoot, manifestPath: loaded.manifestPath });
      results.push({
        manifestPath: result.manifestPath,
        manifestId: result.manifestId,
        releaseKey: result.releaseKey,
        mappings: result.mappings.length,
        conflicts: result.conflicts.length,
        pending: result.pendingAdjudication.length,
        duplicateArtifactNameOwners: result.checks.duplicateArtifactNameOwners,
        timingMs: result.timing.totalMs,
        ok: result.ok,
      });
      if (!result.ok) failed = true;
    } catch (error) {
      failed = true;
      results.push({ manifestPath, ok: false, error: error instanceof Error ? error.message : String(error) });
    }
  }
  if (args.json) console.log(JSON.stringify({ ok: !failed, results }, null, 2));
  else console.table(results);
  if (failed) process.exitCode = 1;
}
