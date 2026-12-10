// 发布溯源：浏览器实际加载资源与 dist/release-manifest 逐文件 SHA-256、构建头对照。
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { PROJECT_ROOT } from './audit-config.mjs';

export async function buildProvenance({ results, releaseManifest }) {
  const distDir = join(PROJECT_ROOT, 'dist');
  const observed = new Map();
  for (const result of results) {
    for (const resource of result.resources) {
      if (!resource.url.includes('127.0.0.1:4321')) continue;
      const path = new URL(resource.url).pathname.replace(/^\//, '').replace(/^$/, 'index.html');
      if (!observed.has(path)) {
        observed.set(path, {
          path,
          status: resource.status,
          contentType: resource.contentType,
          xBuildId: resource.xBuildId,
        });
      }
    }
  }

  const manifestByPath = new Map(releaseManifest.files.map((file) => [file.path, file]));
  let hashMismatches = 0;
  let buildIdMismatches = 0;
  const checked = [];

  for (const [path, item] of observed) {
    const manifestEntry = manifestByPath.get(path);
    let localHash = null;
    let hashMatch = false;
    try {
      localHash = createHash('sha256').update(readFileSync(join(distDir, path))).digest('hex');
      hashMatch = manifestEntry?.sha256 === localHash;
    } catch {
      hashMatch = false;
    }
    if (!hashMatch) hashMismatches += 1;
    const headerMatch = item.xBuildId === releaseManifest.buildId;
    if (!headerMatch) buildIdMismatches += 1;
    checked.push({ ...item, manifestSha256: manifestEntry?.sha256 ?? null, localSha256: localHash, hashMatch, headerMatch });
  }

  const pass = hashMismatches === 0 && buildIdMismatches === 0 && checked.length > 0;
  return {
    schemaVersion: 1,
    generatedAt: new Date().toISOString(),
    buildId: releaseManifest.buildId,
    configHash: releaseManifest.build.configHash,
    gitHead: releaseManifest.build.gitHead,
    observedResourceCount: checked.length,
    hashMismatches,
    buildIdMismatches,
    serverArtifactHashesMatch: hashMismatches === 0,
    serverBuildIdHeadersMatch: buildIdMismatches === 0,
    releaseManifestMatchesLocal: hashMismatches === 0,
    pass,
    resources: checked.sort((a, b) => a.path.localeCompare(b.path)),
  };
}
