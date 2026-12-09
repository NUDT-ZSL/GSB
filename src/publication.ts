import { rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import {
  auditArtifacts,
  writeManifest,
  type PublishManifest,
  type PublishPage,
} from "./artifact-audit.js";
import { stableStringify } from "./canonical.js";
import { hostileCodes } from "./batch.js";
import { renderLandingPage } from "./render.js";
import type {
  BatchVerdict,
  Manuscript,
  ManuscriptDecision,
} from "./types.js";

export function finalizePublication(
  distDir: string,
  manifest: PublishManifest,
  manuscripts: Manuscript[],
  decisions: ManuscriptDecision[],
): {
  manifest: PublishManifest;
  verdict: Omit<BatchVerdict, "decisions" | "decisionDigest" | "recordCap"> & {
    decisions: ManuscriptDecision[];
    decisionDigest: string;
  };
  artifactAudit: ReturnType<typeof auditArtifacts>;
} {
  const accepted = decisions.filter((decision) => decision.disposition === "publish");
  const acceptedById = new Map(accepted.map((decision) => [decision.manuscriptId, decision]));
  const pageById = new Map(manifest.pages.map((page) => [page.manuscriptId, page]));
  const finalPages: PublishPage[] = [];

  for (const page of manifest.pages) {
    const decision = acceptedById.get(page.manuscriptId);
    if (!decision) {
      rmSync(join(distDir, page.path.replace(/^\//, "")), { force: true });
    } else {
      finalPages.push(page);
    }
  }

  const finalManifest: PublishManifest = { ...manifest, pages: finalPages };
  writeManifest(distDir, finalManifest);
  const acceptedManuscripts = manuscripts.filter((manuscript) =>
    acceptedById.has(manuscript.id),
  );
  const landing = renderLandingPage(
    finalManifest.buildId,
    acceptedManuscripts.map((manuscript) => {
      const page = pageById.get(manuscript.id);
      return {
        manuscriptId: manuscript.id,
        title: manuscript.title,
        path: page?.path ?? "/",
      };
    }),
    "/assets/site.css",
  );
  writeFileSync(join(distDir, "index.html"), landing, "utf8");
  const artifactAudit = auditArtifacts(distDir, finalManifest);
  const returned = decisions.filter((decision) => decision.disposition === "return");
  const compliant = manuscripts.filter((manuscript) => hostileCodes(manuscript).length === 0);
  const decisionById = new Map(decisions.map((decision) => [decision.manuscriptId, decision]));
  const compliantReturned = compliant.filter(
    (manuscript) => decisionById.get(manuscript.id)?.disposition === "return",
  ).length;

  return {
    manifest: finalManifest,
    verdict: {
      decision:
        compliantReturned === 0 && accepted.length > 0 ? "publish" : "return",
      publishedCount: accepted.length,
      returnedCount: returned.length,
      compliantReturned,
      falseReturnRate: compliant.length === 0 ? 0 : Number((compliantReturned / compliant.length).toFixed(4)),
      decisions,
      decisionDigest: stableStringify(decisions),
    },
    artifactAudit,
  };
}
