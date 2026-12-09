import { readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";
import { sha256, stableStringify } from "./canonical.js";

export interface PublishPage {
  manuscriptId: string;
  contentDigest: string;
  publicationId: string;
  title: string;
  path: string;
  sha256: string;
}

export interface PublishManifest {
  schemaVersion: "1";
  buildId: string;
  sourceDigest: string;
  generatedBy: "a11y-publish-gate";
  pages: PublishPage[];
}

export interface ArtifactAuditResult {
  debugMapCount: number;
  sourcePathLeakCount: number;
  sourceMappingUrlCount: number;
  manifestHashMatched: boolean;
  pagesMatched: boolean;
}

const SOURCE_PATH_PATTERNS = [
  /\/home\/[^\s"'<>]*src\//i,
  /\/root\/[^\s"'<>]*src\//i,
  /(?:^|["'(\s])src\/[a-z0-9_./-]+\.(?:ts|tsx|css|json)/i,
  /(?:^|["'(\s])node_modules\/[a-z0-9_@./-]+/i,
  /(?:^|["'(\s])vite\.config\.(?:ts|js)/i,
  /(?:^|["'(\s])tsconfig\.json/i,
  /(?:^|["'(\s])\.env(?:\.[a-z0-9]+)?/i,
];

export function listArtifactFiles(directory: string): string[] {
  const result: string[] = [];
  const entries = readdirSync(directory, { withFileTypes: true }).sort((left, right) =>
    left.name.localeCompare(right.name),
  );
  for (const entry of entries) {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) {
      result.push(...listArtifactFiles(path));
    } else if (entry.isFile()) {
      result.push(path);
    }
  }
  return result;
}

export function readManifest(distDir: string): {
  manifest: PublishManifest;
  bytes: Buffer;
  manifestSha256: string;
} {
  const bytes = readFileSync(join(distDir, "publish-manifest.json"));
  const manifest = JSON.parse(bytes.toString("utf8")) as PublishManifest;
  return { manifest, bytes, manifestSha256: sha256(bytes) };
}

export function writeManifest(distDir: string, manifest: PublishManifest): string {
  const bytes = Buffer.from(`${stableStringify(manifest)}\n`, "utf8");
  writeFileSync(join(distDir, "publish-manifest.json"), bytes);
  return sha256(bytes);
}

export function auditArtifacts(
  distDir: string,
  expectedManifest?: PublishManifest,
): ArtifactAuditResult {
  const files = listArtifactFiles(distDir);
  let debugMapCount = 0;
  let sourcePathLeakCount = 0;
  let sourceMappingUrlCount = 0;

  for (const file of files) {
    if (file.endsWith(".map")) {
      debugMapCount += 1;
    }
    const stats = statSync(file);
    if (stats.size > 5 * 1024 * 1024) {
      continue;
    }
    const text = readFileSync(file, "utf8");
    if (/sourceMappingURL=/i.test(text) || /sourcesContent/i.test(text)) {
      sourceMappingUrlCount += 1;
    }
    for (const pattern of SOURCE_PATH_PATTERNS) {
      const matches = text.match(new RegExp(pattern.source, pattern.flags.includes("g") ? pattern.flags : `${pattern.flags}g`));
      if (matches && matches.length > 0) {
        sourcePathLeakCount += matches.length;
      }
    }
  }

  let manifestHashMatched = false;
  let pagesMatched = false;
  try {
    const { manifest, bytes } = readManifest(distDir);
    const hash = sha256(bytes);
    manifestHashMatched =
      hash === sha256(`${stableStringify(manifest)}\n`);
    pagesMatched = manifest.pages.every((page) => {
      try {
        const pageBytes = readFileSync(join(distDir, page.path.replace(/^\//, "")));
        return sha256(pageBytes) === page.sha256;
      } catch {
        return false;
      }
    });
    if (expectedManifest) {
      manifestHashMatched =
        manifestHashMatched && stableStringify(manifest) === stableStringify(expectedManifest);
    }
  } catch {
    manifestHashMatched = false;
    pagesMatched = false;
  }

  return {
    debugMapCount,
    sourcePathLeakCount,
    sourceMappingUrlCount,
    manifestHashMatched,
    pagesMatched,
  };
}

export function sourceRelativePath(distDir: string, path: string): string {
  return relative(distDir, path);
}
