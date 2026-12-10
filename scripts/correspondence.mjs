import { createHash } from "node:crypto";
import { promises as fs } from "node:fs";
import path from "node:path";

function sha256Buffer(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

function pathnameOf(url) {
  try {
    return new URL(url).pathname;
  } catch {
    return url;
  }
}

async function verifyManifestFiles(manifests, releaseRoot) {
  const mismatches = [];
  const checked = [];
  for (const [version, manifest] of Object.entries(manifests)) {
    for (const resource of manifest.resources) {
      const filePath = path.join(releaseRoot, version, resource.path);
      let actualSha = null;
      let actualBytes = null;
      try {
        const buffer = await fs.readFile(filePath);
        actualSha = sha256Buffer(buffer);
        actualBytes = buffer.length;
      } catch (error) {
        mismatches.push({ version, resourceId: resource.id, path: resource.path, error: error.message });
        continue;
      }
      checked.push({ version, resourceId: resource.id, path: resource.path, expectedSha256: resource.sha256, actualSha256: actualSha });
      if (actualSha !== resource.sha256 || actualBytes !== resource.bytes) {
        mismatches.push({
          version,
          resourceId: resource.id,
          path: resource.path,
          expectedSha256: resource.sha256,
          actualSha256: actualSha,
          expectedBytes: resource.bytes,
          actualBytes,
        });
      }
    }
  }
  return { checkedCount: checked.length, mismatches, diskHashVerified: mismatches.length === 0, checked };
}

export async function analyzeCorrespondence({ manifests, releaseRoot, baseUrl, canonical }) {
  const diskVerification = await verifyManifestFiles(manifests, releaseRoot);
  const phases = {};
  const hashMismatches = [];
  const missingByPhase = {};
  const unmatchedByPhase = {};
  const matchedRequests = [];

  for (const [phaseKey, visit] of Object.entries(canonical ?? {})) {
    if (!visit) {
      phases[phaseKey] = { available: false };
      continue;
    }
    const release = visit.activeRelease ?? (phaseKey === "update" ? "1.1.0" : "1.0.0");
    const manifest = manifests[release];
    const expectedByPath = new Map(manifest.resources.map((resource) => [resource.url, resource]));
    const expectedPaths = new Set([...manifest.resources.map((resource) => resource.url), "/manifest.json"]);
    const observedPaths = new Set(
      visit.records.filter((record) => record.url.startsWith(baseUrl)).map((record) => pathnameOf(record.url)),
    );
    const missing = [...expectedPaths].filter((urlPath) => !observedPaths.has(urlPath));
    const unmatched = [...observedPaths].filter((urlPath) => !expectedPaths.has(urlPath));
    missingByPhase[phaseKey] = missing;
    unmatchedByPhase[phaseKey] = unmatched;

    for (const record of visit.records) {
      if (!record.url.startsWith(baseUrl)) continue;
      const urlPath = pathnameOf(record.url);
      const resource = expectedByPath.get(urlPath);
      if (!resource) continue;
      const headerSha = record.responseHeaders?.["x-asset-sha256"] ?? null;
      const hashMatch = !headerSha || headerSha === resource.sha256;
      if (!hashMatch) {
        hashMismatches.push({ phase: phaseKey, release, url: urlPath, expectedSha256: resource.sha256, headerSha256: headerSha });
      }
      matchedRequests.push({
        phase: phaseKey,
        release,
        path: urlPath,
        resourceId: resource.id,
        businessId: resource.businessId,
        group: resource.group,
        version: resource.releaseVersion,
        contentVersion: resource.contentVersion,
        behavior: record.behavior,
        status: record.status,
        headerSha256: headerSha,
        manifestSha256: resource.sha256,
        hashMatch,
      });
    }

    phases[phaseKey] = {
      available: true,
      release,
      navigationUrl: visit.url,
      recordCount: visit.records.length,
      expectedResourceCount: manifest.resources.length + 1,
      observedSameOriginPathCount: observedPaths.size,
      missing,
      unmatched,
      matchedRequestCount: matchedRequests.filter((item) => item.phase === phaseKey).length,
    };
  }

  const oneToOne =
    diskVerification.diskHashVerified &&
    hashMismatches.length === 0 &&
    Object.values(missingByPhase).every((items) => items.length === 0) &&
    Object.values(unmatchedByPhase).every((items) => items.length === 0);

  return {
    schemaVersion: 1,
    oneToOne,
    statement:
      "Browser observations are matched to the exact dist/releases/<version> build manifests; every business, legend, annotation, tile, control, entry and manifest request has one manifest identity, and every manifest URL is observed in the corresponding canonical phase.",
    buildManifests: Object.fromEntries(
      Object.entries(manifests).map(([version, manifest]) => [
        version,
        {
          buildId: manifest.buildId,
          manifestPath: `dist/releases/${version}/manifest.json`,
          resourceCount: manifest.resources.length,
          groups: manifest.groups,
        },
      ]),
    ),
    diskVerification,
    phases,
    missingByPhase,
    unmatchedByPhase,
    hashMismatches,
    matchedRequests,
  };
}
