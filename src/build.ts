import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { build as viteBuild } from "vite";
import {
  canonicalizeBatch,
  manuscriptDigest,
  type CanonicalBatch,
} from "./batch.js";
import { contentDigest, publicationId, sha256, stableStringify } from "./canonical.js";
import { auditArtifacts, type ArtifactAuditResult, type PublishManifest, type PublishPage } from "./artifact-audit.js";
import { renderLandingPage, renderManuscriptPage } from "./render.js";
import { baseBatch } from "./manuscripts.js";
import type { Manuscript } from "./types.js";
import { listArtifactFiles } from "./artifact-audit.js";

export interface BuildResult {
  batch: CanonicalBatch;
  manifest: PublishManifest;
  manifestSha256: string;
  distDir: string;
  artifactAudit: ArtifactAuditResult;
}

export interface BuildOptions {
  rootDir?: string;
  distDir?: string;
  batch?: Manuscript[];
  runVite?: boolean;
}

export async function buildProject(options: BuildOptions = {}): Promise<BuildResult> {
  const rootDir = resolve(options.rootDir ?? process.cwd());
  const distDir = resolve(options.distDir ?? join(rootDir, "dist"));
  const canonical = canonicalizeBatch(options.batch ?? baseBatch());

  if (options.runVite !== false) {
    await viteBuild({
      root: rootDir,
      configFile: join(rootDir, "vite.config.ts"),
      logLevel: "error",
      build: {
        outDir: distDir,
        emptyOutDir: true,
        sourcemap: false,
      },
    });
  }

  const sourceDigest = contentDigest({
    schemaVersion: "1",
    manuscripts: canonical.manuscripts.map((manuscript) => ({
      id: manuscript.id,
      digest: manuscriptDigest(manuscript),
    })),
  });
  const buildId = sha256(`a11y-publish-gate/v1\u0000${sourceDigest}`).slice(0, 32);
  const cssHref = "/assets/site.css";
  const pagesDir = join(distDir, "p");
  mkdirSync(pagesDir, { recursive: true });

  const pages: PublishPage[] = [];
  for (const manuscript of canonical.manuscripts) {
    const digest = manuscriptDigest(manuscript);
    const pubId = publicationId(manuscript.id, digest);
    const pagePath = `/p/${pubId}.html`;
    const html = renderManuscriptPage(manuscript, {
      buildId,
      publicationId: pubId,
      cssHref,
    });
    writeFileSync(join(distDir, pagePath.replace(/^\//, "")), html, "utf8");
    pages.push({
      manuscriptId: manuscript.id,
      contentDigest: digest,
      publicationId: pubId,
      title: manuscript.title,
      path: pagePath,
      sha256: sha256(html),
    });
  }

  const manifest: PublishManifest = {
    schemaVersion: "1",
    buildId,
    sourceDigest,
    generatedBy: "a11y-publish-gate",
    pages,
  };
  const manifestText = `${stableStringify(manifest)}\n`;
  if (existsSync(join(distDir, "assets", "site.css")) === false) {
    throw new Error("Vite build did not produce /assets/site.css");
  }
  const landing = renderLandingPage(
    buildId,
    canonical.manuscripts.map((manuscript) => ({
      manuscriptId: manuscript.id,
      title: manuscript.title,
      path: pages.find((page) => page.manuscriptId === manuscript.id)?.path ?? "/",
    })),
    cssHref,
  );
  writeFileSync(join(distDir, "index.html"), landing, "utf8");
  writeFileSync(join(distDir, "publish-manifest.json"), manifestText, "utf8");

  for (const file of listArtifactFiles(distDir)) {
    if (file.endsWith(".map")) {
      rmSync(file, { force: true });
    }
  }

  const artifactAudit = auditArtifacts(distDir, manifest);
  return {
    batch: canonical,
    manifest,
    manifestSha256: sha256(Buffer.from(manifestText, "utf8")),
    distDir,
    artifactAudit,
  };
}

export function loadBuiltManifest(distDir: string): PublishManifest {
  return JSON.parse(readFileSync(join(distDir, "publish-manifest.json"), "utf8")) as PublishManifest;
}
