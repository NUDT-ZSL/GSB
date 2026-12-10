import { createHash } from "node:crypto";
import { cp, mkdir, readFile, readdir, rm, stat, writeFile } from "node:fs/promises";
import { join, relative, resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const dist = join(root, "dist");
const evidence = join(dist, "evidence");
const generated = new Set([
  "evidence/build.json",
  "evidence/artifact-manifest.json",
  "evidence/session-report.json",
  "evidence/screenshots/broadband.png",
  "evidence/screenshots/mobile-weak.png"
]);

await mkdir(evidence, { recursive: true });
await rm(join(evidence, "session-report.json"), { force: true });
await rm(join(evidence, "screenshots"), { recursive: true, force: true });
await cp(join(root, "data/corpus.json"), join(evidence, "corpus.json"));
await cp(join(root, "data/site-contract.json"), join(evidence, "site-contract.json"));

async function walk(directory) {
  const entries = await readdir(directory, { withFileTypes: true });
  const files = [];
  for (const entry of entries.sort((left, right) => left.name.localeCompare(right.name))) {
    const absolute = join(directory, entry.name);
    if (entry.isDirectory()) {
      files.push(...await walk(absolute));
    } else if (entry.isFile()) {
      files.push(absolute);
    }
  }
  return files;
}

const hash = createHash("sha256");
let hashedFileCount = 0;
for (const file of await walk(dist)) {
  const relativePath = relative(dist, file).replaceAll("\\", "/");
  if (generated.has(relativePath)) continue;
  const content = await readFile(file);
  hash.update(relativePath);
  hash.update("\0");
  hash.update(content);
  hash.update("\0");
  hashedFileCount += 1;
}

const buildId = hash.digest("hex");
const corpusContent = await readFile(join(root, "data/corpus.json"));
const contractContent = await readFile(join(root, "data/site-contract.json"));
const buildMetadata = {
  schemaVersion: "1.0",
  buildId,
  generatedAt: new Date().toISOString(),
  generator: "vite + finalize-build.mjs",
  outputFilesHashed: hashedFileCount,
  corpus: {
    path: "/evidence/corpus.json",
    sha256: createHash("sha256").update(corpusContent).digest("hex")
  },
  contract: {
    path: "/evidence/site-contract.json",
    sha256: createHash("sha256").update(contractContent).digest("hex")
  }
};

const artifactManifest = {
  schemaVersion: "1.0",
  buildId,
  reportPath: "/evidence/session-report.json",
  labPath: "/internal/lab.html",
  buildPath: "/evidence/build.json",
  publicPaths: [
    "/",
    "/audit.html",
    "/evidence/build.json",
    "/evidence/artifact-manifest.json",
    "/evidence/session-report.json",
    "/evidence/corpus.json",
    "/evidence/site-contract.json",
    "/fonts/field-guide-sans.woff2",
    "/fonts/OFL.txt",
    "/media/field-guide-plate.svg",
    "/offline/species-field-guide.txt"
  ],
  internalPaths: [
    "/internal/lab.html",
    "/.vite/manifest.json",
    "/evidence/screenshots/broadband.png",
    "/evidence/screenshots/mobile-weak.png"
  ]
};

const overlap = artifactManifest.publicPaths.filter((path) => artifactManifest.internalPaths.includes(path));
if (overlap.length > 0) {
  throw new Error(`Artifact scope conflict: ${overlap.join(", ")}`);
}

await writeFile(join(evidence, "build.json"), `${JSON.stringify(buildMetadata, null, 2)}\n`);
await writeFile(join(evidence, "artifact-manifest.json"), `${JSON.stringify(artifactManifest, null, 2)}\n`);

console.log(`Build ${buildId.slice(0, 16)} finalized over ${hashedFileCount} files.`);
