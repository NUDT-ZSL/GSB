import { createHash } from "node:crypto";
import { promises as fs } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";
import {
  TILE_GRID,
  createAnnotations,
  createLegend,
  renderProfile,
  renderTilePng,
  cropTilePixels,
  tileBusinessId,
} from "./geo-assets.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const DIST_DIR = path.join(ROOT, "dist");
const RELEASES_DIR = path.join(DIST_DIR, "releases");
const ACTIVE_LINK = path.join(DIST_DIR, "active");
const PAGE_JS = path.join(ROOT, "work", "page", "app.js");
const PAGE_CSS = path.join(ROOT, "src", "page", "styles.css");
const PAGE_HTML_TEMPLATE = path.join(ROOT, "src", "page", "index.html");

const RELEASE_SPECS = [
  {
    id: "1.0.0",
    sequence: "v1",
    label: "基线剖面发布",
    revision: 0,
    releasedAt: "2026-12-09T09:00:00+08:00",
  },
  {
    id: "1.1.0",
    sequence: "v2",
    label: "图例与西北剖面修订",
    revision: 1,
    releasedAt: "2026-12-10T09:30:00+08:00",
  },
];

const GROUP_ORDER = ["entry", "controls", "legend", "annotation", "profileLayer"];

function sha256(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

function shortHash(buffer) {
  return sha256(buffer).slice(0, 12);
}

async function ensureDirectory(directory) {
  await fs.mkdir(directory, { recursive: true });
}

async function writeFile(relativePath, buffer) {
  const absolutePath = path.join(DIST_DIR, relativePath);
  await ensureDirectory(path.dirname(absolutePath));
  await fs.writeFile(absolutePath, buffer);
  return absolutePath;
}

async function listProjectSourceFiles(directory, relativePrefix = "") {
  const entries = await fs.readdir(directory, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const absolutePath = path.join(directory, entry.name);
    const relativePath = relativePrefix ? `${relativePrefix}/${entry.name}` : entry.name;
    if (entry.isDirectory()) {
      if (["node_modules", "dist", "work", "artifacts", ".git"].includes(entry.name)) continue;
      files.push(...(await listProjectSourceFiles(absolutePath, relativePath)));
    } else if (entry.isFile() && /\.(ts|mjs|css|html|json)$/.test(entry.name)) {
      files.push(relativePath);
    }
  }
  return files.sort();
}

export function pixelDifference(oldPixels, newPixels) {
  let changedPixels = 0;
  let minX = TILE_GRID.tileSize;
  let minY = TILE_GRID.tileSize;
  let maxX = -1;
  let maxY = -1;
  let deltaSum = 0;
  for (let y = 0; y < TILE_GRID.tileSize; y += 1) {
    for (let x = 0; x < TILE_GRID.tileSize; x += 1) {
      const offset = (y * TILE_GRID.tileSize + x) * 4;
      const delta =
        Math.abs(oldPixels[offset] - newPixels[offset]) +
        Math.abs(oldPixels[offset + 1] - newPixels[offset + 1]) +
        Math.abs(oldPixels[offset + 2] - newPixels[offset + 2]);
      if (delta > 12) {
        changedPixels += 1;
        deltaSum += delta;
        minX = Math.min(minX, x);
        minY = Math.min(minY, y);
        maxX = Math.max(maxX, x);
        maxY = Math.max(maxY, y);
      }
    }
  }
  return {
    changedPixels,
    totalPixels: TILE_GRID.tileSize * TILE_GRID.tileSize,
    changedPixelRatio: Number((changedPixels / (TILE_GRID.tileSize * TILE_GRID.tileSize)).toFixed(4)),
    boundingBox: changedPixels ? { x: minX, y: minY, width: maxX - minX + 1, height: maxY - minY + 1 } : null,
    meanRgbDeltaOverChanged: changedPixels ? Number((deltaSum / changedPixels / 3).toFixed(2)) : 0,
  };
}

async function generateRelease(spec, sourceDigest, criticalTileIds) {
  const appBuffer = await fs.readFile(PAGE_JS);
  const cssBuffer = await fs.readFile(PAGE_CSS);
  const htmlTemplate = await fs.readFile(PAGE_HTML_TEMPLATE, "utf8");
  const annotation = createAnnotations();
  const annotationBuffer = Buffer.from(JSON.stringify(annotation, null, 2), "utf8");
  const legend = createLegend(spec);
  const legendDataBuffer = Buffer.from(JSON.stringify(legend.data, null, 2), "utf8");
  const scene = renderProfile(spec.revision);

  const files = [];
  const descriptors = [];
  const tilePixels = new Map();

  const addAsset = (descriptor, buffer, relativePath) => {
    const digest = sha256(buffer);
    const finalPath = relativePath.replace("__HASH__", digest.slice(0, 12));
    descriptor.path = finalPath;
    descriptor.url = `/${finalPath}`;
    descriptor.sha256 = digest;
    descriptor.bytes = buffer.length;
    files.push({ relativePath: path.join("releases", spec.id, finalPath), buffer, descriptor });
    descriptors.push(descriptor);
    return descriptor;
  };

  addAsset(
    {
      id: "control:app",
      businessId: "control:app",
      group: "controls",
      kind: "js",
      releaseVersion: spec.id,
      contentVersion: "1.0.0",
      cachePolicy: "immutable",
      critical: false,
    },
    appBuffer,
    "assets/app.__HASH__.js",
  );

  addAsset(
    {
      id: "control:styles",
      businessId: "control:styles",
      group: "controls",
      kind: "css",
      releaseVersion: spec.id,
      contentVersion: "1.0.0",
      cachePolicy: "immutable",
      critical: false,
    },
    cssBuffer,
    "assets/styles.__HASH__.css",
  );

  addAsset(
    {
      id: "legend:strip",
      businessId: "legend:strip",
      group: "legend",
      kind: "svg",
      releaseVersion: spec.id,
      contentVersion: spec.id,
      cachePolicy: "immutable",
      critical: true,
    },
    legend.svg,
    "legend/legend-strip.__HASH__.svg",
  );

  addAsset(
    {
      id: "legend:data",
      businessId: "legend:data",
      group: "legend",
      kind: "json",
      releaseVersion: spec.id,
      contentVersion: spec.id,
      cachePolicy: "immutable",
      critical: true,
    },
    legendDataBuffer,
    "legend/legend-data.__HASH__.json",
  );

  addAsset(
    {
      id: "annotation:lithology",
      businessId: "annotation:lithology",
      group: "annotation",
      kind: "json",
      releaseVersion: spec.id,
      contentVersion: annotation.annotationVersion,
      cachePolicy: "immutable",
      critical: false,
    },
    annotationBuffer,
    "annotations/lithology.__HASH__.json",
  );

  for (let row = 0; row < TILE_GRID.rows; row += 1) {
    for (let col = 0; col < TILE_GRID.cols; col += 1) {
      const tileId = tileBusinessId(row, col);
      const png = renderTilePng(scene, row, col);
      const cropPixels = cropTilePixels(scene, row, col);
      tilePixels.set(tileId, cropPixels);
      addAsset(
        {
          id: tileId,
          businessId: tileId,
          group: "profileLayer",
          kind: "png",
          tileId,
          row,
          col,
          releaseVersion: spec.id,
          contentVersion: spec.id,
          cachePolicy: "immutable",
          critical: criticalTileIds.has(tileId),
          pixelSha256: sha256(cropPixels),
        },
        png,
        `tiles/${tileId}.__HASH__.png`,
      );
    }
  }

  const resourceFingerprint = createHash("sha256")
    .update(JSON.stringify(descriptors.map((resource) => [resource.businessId, resource.url, resource.sha256])))
    .digest("hex");
  const buildId = `geo-profile-${spec.id}-${resourceFingerprint.slice(0, 10)}`;
  const generatedAt = new Date(spec.releasedAt).toISOString();

  const bootstrapResources = [
    ...descriptors.map((resource) => ({
      id: resource.id,
      businessId: resource.businessId,
      group: resource.group,
      kind: resource.kind,
      url: resource.url,
      version: resource.releaseVersion,
      contentVersion: resource.contentVersion,
      critical: Boolean(resource.critical),
      ...(resource.tileId ? { tileId: resource.tileId, row: resource.row, col: resource.col } : {}),
    })),
    {
      id: "entry:index",
      businessId: "page:index",
      group: "entry",
      kind: "html",
      url: "/index.html",
      version: spec.id,
      contentVersion: spec.id,
      critical: false,
    },
  ];

  const preloadLinks = descriptors
    .filter((resource) => resource.critical && (resource.kind === "png" || resource.kind === "svg"))
    .map((resource) => `    <link rel="preload" as="image" href="${resource.url}" />`)
    .join("\n");

  const cssDescriptor = descriptors.find((resource) => resource.id === "control:styles");
  const appDescriptor = descriptors.find((resource) => resource.id === "control:app");
  const bootstrapJson = JSON.stringify(
    {
      schemaVersion: 1,
      buildId,
      releaseVersion: spec.id,
      profileVersion: spec.id,
      legendVersion: spec.id,
      manifestUrl: "/manifest.json",
      generatedAt,
      resources: bootstrapResources,
    },
    null,
    2,
  ).replaceAll("<", "\\u003c");

  const html = htmlTemplate
    .replaceAll("__CSS_URL__", cssDescriptor.url)
    .replaceAll("__APP_URL__", appDescriptor.url)
    .replaceAll("__PRELOAD_LINKS__", preloadLinks)
    .replaceAll("__BOOTSTRAP_JSON__", bootstrapJson)
    .replaceAll("__PROFILE_VERSION__", spec.id)
    .replaceAll("__LEGEND_VERSION__", spec.id);
  const htmlBuffer = Buffer.from(html, "utf8");
  const htmlDescriptor = {
    id: "entry:index",
    businessId: "page:index",
    group: "entry",
    kind: "html",
    path: "index.html",
    url: "/index.html",
    releaseVersion: spec.id,
    contentVersion: spec.id,
    sha256: sha256(htmlBuffer),
    bytes: htmlBuffer.length,
    cachePolicy: "revalidate",
    critical: false,
  };
  descriptors.push(htmlDescriptor);

  const orderedResources = [htmlDescriptor, ...descriptors.filter((resource) => resource.id !== "entry:index")].sort(
    (left, right) => {
      const groupDifference = GROUP_ORDER.indexOf(left.group) - GROUP_ORDER.indexOf(right.group);
      if (groupDifference !== 0) return groupDifference;
      return left.id.localeCompare(right.id);
    },
  );

  const groupSummaries = {};
  for (const group of GROUP_ORDER) {
    const resources = orderedResources.filter((resource) => resource.group === group);
    groupSummaries[group] = {
      count: resources.length,
      bytes: resources.reduce((sum, resource) => sum + resource.bytes, 0),
      resourceIds: resources.map((resource) => resource.id),
    };
  }

  const manifest = {
    schemaVersion: 1,
    project: "geo-profile-release-audit",
    buildId,
    generatedAt,
    sourceDigest,
    release: {
      id: spec.id,
      sequence: spec.sequence,
      label: spec.label,
      releasedAt: spec.releasedAt,
      profileLayerVersion: spec.id,
      legendVersion: spec.id,
    },
    cachePolicy: {
      contentHashedAssets: "public, max-age=31536000, immutable",
      entryAndManifest: "no-cache",
      validator: "strong SHA-256 ETag",
    },
    networkProfile: { bandwidthMbps: 1, rttMs: 200, downloadBytesPerSecond: 125000 },
    thresholds: {
      warmConditionalFullDownloadRatioMax: 0.2,
      staleHitTolerance: 0,
      updateCriticalAvailableMsMax: 1200,
      repeatCacheHitRateMin: 0.7,
      sessionFullBytesMaxMedianRatioMax: 1.3,
      clsMax: 0.05,
      auditDurationMsMax: 600000,
      browserPeakMemoryBytesMax: 1073741824,
    },
    groups: groupSummaries,
    resources: orderedResources,
  };
  const manifestBuffer = Buffer.from(JSON.stringify(manifest, null, 2) + "\n", "utf8");

  const assetIndex = {};
  for (const file of [...files.map((entry) => ({ relativePath: entry.relativePath, buffer: entry.buffer, descriptor: entry.descriptor })), {
    relativePath: path.join("releases", spec.id, "index.html"),
    buffer: htmlBuffer,
    descriptor: htmlDescriptor,
  }, {
    relativePath: path.join("releases", spec.id, "manifest.json"),
    buffer: manifestBuffer,
    descriptor: null,
  }]) {
    const relativeFromRelease = path.relative(path.join("releases", spec.id), file.relativePath).split(path.sep).join("/");
    const digest = sha256(file.buffer);
    assetIndex[relativeFromRelease] = {
      sha256: digest,
      bytes: file.buffer.length,
      etag: `"${digest}"`,
      cachePolicy: file.descriptor?.cachePolicy ?? (relativeFromRelease === "manifest.json" ? "revalidate" : "immutable"),
      resourceId: file.descriptor?.id ?? "release-manifest",
      businessId: file.descriptor?.businessId ?? "release-manifest",
      releaseVersion: spec.id,
    };
  }
  const assetIndexBuffer = Buffer.from(JSON.stringify(assetIndex, null, 2) + "\n", "utf8");
  assetIndex["asset-index.json"] = {
    sha256: sha256(assetIndexBuffer),
    bytes: assetIndexBuffer.length,
    etag: `"${sha256(assetIndexBuffer)}"`,
    cachePolicy: "revalidate",
    resourceId: "asset-index",
    businessId: "asset-index",
    releaseVersion: spec.id,
  };

  await fs.rm(path.join(RELEASES_DIR, spec.id), { recursive: true, force: true });
  for (const file of files) {
    await writeFile(file.relativePath, file.buffer);
  }
  await writeFile(path.join("releases", spec.id, "index.html"), htmlBuffer);
  await writeFile(path.join("releases", spec.id, "manifest.json"), manifestBuffer);
  await writeFile(path.join("releases", spec.id, "asset-index.json"), assetIndexBuffer);

  return { spec, manifest, files, tilePixels, assetIndex };
}

function buildVersionDiff(v1, v2) {
  const oldByBusiness = new Map(v1.manifest.resources.map((resource) => [resource.businessId, resource]));
  const mappings = [];
  const changedBusinessIds = [];
  const reusedBusinessIds = [];

  for (const newResource of v2.manifest.resources) {
    const oldResource = oldByBusiness.get(newResource.businessId);
    if (!oldResource) continue;
    const changed = oldResource.sha256 !== newResource.sha256;
    if (changed) changedBusinessIds.push(newResource.businessId);
    else reusedBusinessIds.push(newResource.businessId);

    const differences = [];
    if (changed) {
      differences.push("content-sha256-changed");
      if (oldResource.bytes !== newResource.bytes) {
        differences.push(`bytes ${oldResource.bytes} -> ${newResource.bytes}`);
      }
      if (newResource.group === "profileLayer") {
        const oldPixels = v1.tilePixels.get(newResource.businessId);
        const newPixels = v2.tilePixels.get(newResource.businessId);
        if (oldPixels && newPixels) {
          const pixelDiff = pixelDifference(oldPixels, newPixels);
          differences.push(`pixel-diff ${pixelDiff.changedPixels}/${pixelDiff.totalPixels}`);
          mappings.push({
            businessId: newResource.businessId,
            group: newResource.group,
            kind: newResource.kind,
            correspondence: "stable-business-id-to-content-hashed-new-url",
            old: {
              resourceId: oldResource.id,
              version: oldResource.releaseVersion,
              contentVersion: oldResource.contentVersion,
              url: oldResource.url,
              sha256: oldResource.sha256,
              bytes: oldResource.bytes,
            },
            new: {
              resourceId: newResource.id,
              version: newResource.releaseVersion,
              contentVersion: newResource.contentVersion,
              url: newResource.url,
              sha256: newResource.sha256,
              bytes: newResource.bytes,
            },
            changed: true,
            determinableDifferences: differences,
            pixelDiff,
          });
          continue;
        }
      }
      if (newResource.businessId === "legend:data") {
        const oldData = JSON.parse(v1.files.find((file) => file.descriptor?.id === "legend:data")?.buffer.toString("utf8") ?? "{}");
        const newData = JSON.parse(v2.files.find((file) => file.descriptor?.id === "legend:data")?.buffer.toString("utf8") ?? "{}");
        differences.push(`revision ${oldData.revision} -> ${newData.revision}`);
        const colorChanges = newData.items
          .map((item, index) => ({ code: item.code, oldColor: oldData.items[index]?.color, newColor: item.color }))
          .filter((change) => change.oldColor !== change.newColor);
        if (colorChanges.length) differences.push(`legend-color-changes ${JSON.stringify(colorChanges)}`);
        mappings.push({
          businessId: newResource.businessId,
          group: newResource.group,
          kind: newResource.kind,
          correspondence: "stable-business-id-to-content-hashed-new-url",
          old: { resourceId: oldResource.id, version: oldResource.releaseVersion, contentVersion: oldResource.contentVersion, url: oldResource.url, sha256: oldResource.sha256, bytes: oldResource.bytes },
          new: { resourceId: newResource.id, version: newResource.releaseVersion, contentVersion: newResource.contentVersion, url: newResource.url, sha256: newResource.sha256, bytes: newResource.bytes },
          changed: true,
          determinableDifferences: differences,
          colorChanges,
        });
        continue;
      }
      if (newResource.businessId === "legend:strip") {
        mappings.push({
          businessId: newResource.businessId,
          group: newResource.group,
          kind: newResource.kind,
          correspondence: "stable-business-id-to-content-hashed-new-url",
          old: { resourceId: oldResource.id, version: oldResource.releaseVersion, contentVersion: oldResource.contentVersion, url: oldResource.url, sha256: oldResource.sha256, bytes: oldResource.bytes },
          new: { resourceId: newResource.id, version: newResource.releaseVersion, contentVersion: newResource.contentVersion, url: newResource.url, sha256: newResource.sha256, bytes: newResource.bytes },
          changed: true,
          determinableDifferences: differences,
          visualDifference: "SVG version label, K swatch color and revision annotation changed",
        });
        continue;
      }
    }
    mappings.push({
      businessId: newResource.businessId,
      group: newResource.group,
      kind: newResource.kind,
      correspondence: changed ? "stable-business-id-to-content-hashed-new-url" : "identical-content-hashed-url-reused",
      old: { resourceId: oldResource.id, version: oldResource.releaseVersion, contentVersion: oldResource.contentVersion, url: oldResource.url, sha256: oldResource.sha256, bytes: oldResource.bytes },
      new: { resourceId: newResource.id, version: newResource.releaseVersion, contentVersion: newResource.contentVersion, url: newResource.url, sha256: newResource.sha256, bytes: newResource.bytes },
      changed,
      determinableDifferences: differences,
    });
  }

  const immutableSameUrlConflict = [];
  const stableRevalidatedSameUrl = [];
  for (const mapping of mappings.filter((item) => item.changed)) {
    const oldResource = oldByBusiness.get(mapping.businessId);
    if (mapping.old.url === mapping.new.url) {
      if (oldResource?.cachePolicy === "immutable") {
        immutableSameUrlConflict.push(mapping.businessId);
      } else {
        stableRevalidatedSameUrl.push(mapping.businessId);
      }
    }
  }
  const duplicateUrlAcrossRelease = new Map();
  for (const release of [v1, v2]) {
    for (const resource of release.manifest.resources) {
      const key = `${release.spec.id}:${resource.url}`;
      duplicateUrlAcrossRelease.set(key, (duplicateUrlAcrossRelease.get(key) ?? 0) + 1);
    }
  }

  return {
    generatedAt: new Date().toISOString(),
    fromRelease: v1.spec.id,
    toRelease: v2.spec.id,
    changedBusinessIds,
    reusedBusinessIds,
    changedCount: changedBusinessIds.length,
    reusedCount: reusedBusinessIds.length,
    mappings,
    versionIdentifierPolicy: {
      changedImmutableContentUsesNewContentHashUrl: immutableSameUrlConflict.length === 0,
      immutableSameUrlDifferentContentCount: immutableSameUrlConflict.length,
      stableRevalidatedSameUrl,
      stableEntryAndManifestUseRevalidation: true,
      immutableAssetsHaveLongMaxAge: true,
      conflictConclusion: immutableSameUrlConflict.length === 0 ? "no-version-identifier-conflict" : "version-identifier-conflict",
      conflictResources: immutableSameUrlConflict,
    },
  };
}

async function main() {
  await fs.rm(DIST_DIR, { recursive: true, force: true });
  await ensureDirectory(RELEASES_DIR);

  const sourceFiles = await listProjectSourceFiles(ROOT);
  const sourceRecords = await Promise.all(
    sourceFiles.map(async (relativePath) => {
      const buffer = await fs.readFile(path.join(ROOT, relativePath));
      return { path: relativePath, sha256: sha256(buffer), bytes: buffer.length };
    }),
  );
  const sourceDigest = sha256(Buffer.from(JSON.stringify(sourceRecords)));

  const baselineScene = renderProfile(RELEASE_SPECS[0].revision);
  const updatedScene = renderProfile(RELEASE_SPECS[1].revision);
  const criticalTileIds = new Set();
  for (let row = 0; row < TILE_GRID.rows; row += 1) {
    for (let col = 0; col < TILE_GRID.cols; col += 1) {
      const tileId = tileBusinessId(row, col);
      const difference = pixelDifference(
        cropTilePixels(baselineScene, row, col),
        cropTilePixels(updatedScene, row, col),
      );
      if (difference.changedPixels > 0) criticalTileIds.add(tileId);
    }
  }

  const releases = [];
  for (const spec of RELEASE_SPECS) {
    releases.push(await generateRelease(spec, sourceDigest, criticalTileIds));
  }

  const versionDiff = buildVersionDiff(releases[0], releases[1]);
  await fs.writeFile(path.join(DIST_DIR, "version-diff.json"), JSON.stringify(versionDiff, null, 2) + "\n");

  let gitSha = "unknown";
  try {
    gitSha = execFileSync("git", ["rev-parse", "HEAD"], { cwd: ROOT, encoding: "utf8" }).trim();
  } catch {
    gitSha = "unavailable";
  }

  const provenance = {
    schemaVersion: 1,
    generatedAt: new Date().toISOString(),
    command: "npm run build",
    nodeVersion: process.version,
    platform: process.platform,
    gitSha,
    sourceDigest,
    sourceFiles: sourceRecords,
    releases: releases.map((release) => ({
      version: release.spec.id,
      buildId: release.manifest.buildId,
      manifestPath: `dist/releases/${release.spec.id}/manifest.json`,
      manifestSha256: sha256(Buffer.from(JSON.stringify(release.manifest))),
      resourceCount: release.manifest.resources.length,
      businessInventoryBytes: release.manifest.groups.profileLayer.bytes +
        release.manifest.groups.legend.bytes +
        release.manifest.groups.annotation.bytes,
      totalArtifactBytes: Object.values(release.assetIndex).reduce((sum, entry) => sum + entry.bytes, 0),
    })),
    activeSymlink: "dist/active -> dist/releases/1.0.0",
    observationRule: "Audit starts a local static server with root dist/active and switches only this symlink during the version-update sequence.",
  };
  await fs.writeFile(path.join(DIST_DIR, "build-provenance.json"), JSON.stringify(provenance, null, 2) + "\n");
  await fs.symlink(path.join("releases", RELEASE_SPECS[0].id), ACTIVE_LINK, "dir");

  console.log("[build] source digest", sourceDigest.slice(0, 16));
  for (const release of releases) {
    const businessBytes = release.manifest.groups.profileLayer.bytes +
      release.manifest.groups.legend.bytes +
      release.manifest.groups.annotation.bytes;
    console.log(
      `[build] ${release.spec.id}: ${release.manifest.resources.length} resources, ` +
      `business inventory ${businessBytes} bytes, build ${release.manifest.buildId}`,
    );
  }
  console.log(`[build] changed business IDs: ${versionDiff.changedBusinessIds.join(", ")}`);
  console.log(`[build] critical tile IDs: ${[...criticalTileIds].join(", ")}`);
  console.log("[build] wrote dist/releases/{1.0.0,1.1.0}, dist/version-diff.json, dist/build-provenance.json");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
