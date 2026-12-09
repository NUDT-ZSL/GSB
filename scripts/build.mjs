import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import {
  copyFileSync,
  cpSync,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  statSync,
  writeFileSync
} from "node:fs";
import { dirname, resolve, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const dist = resolve(root, "dist");
const artifacts = resolve(root, "artifacts");
const policy = JSON.parse(readFileSync(resolve(root, "policy/evaluation-policy.json"), "utf8"));

function sha256File(path) {
  return createHash("sha256").update(readFileSync(path)).digest("hex");
}

function walkFiles(directory) {
  if (!existsSync(directory)) return [];
  const result = [];
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const path = resolve(directory, entry.name);
    if (entry.isDirectory()) result.push(...walkFiles(path));
    else if (entry.isFile()) result.push(path);
  }
  return result.sort();
}

function fingerprintPaths(paths) {
  const hash = createHash("sha256");
  for (const path of paths.sort()) {
    const relativePath = relative(root, path).replaceAll("\\", "/");
    hash.update(relativePath);
    hash.update(readFileSync(path));
  }
  return hash.digest("hex");
}

const sourceInputs = [
  ...walkFiles(resolve(root, "src/web")).filter((path) => !path.includes("/fonts/")),
  ...walkFiles(resolve(root, "policy")),
  resolve(root, "tsconfig.json"),
  resolve(root, "package.json"),
  resolve(root, "corpus/poster-corpus.json")
].filter((path) => existsSync(path));
const sourceFingerprint = fingerprintPaths(sourceInputs);
const buildId = sourceFingerprint.slice(0, 16);

rmSync(dist, { recursive: true, force: true });
mkdirSync(resolve(dist, "assets"), { recursive: true });
mkdirSync(resolve(dist, "data"), { recursive: true });
mkdirSync(resolve(dist, "policy"), { recursive: true });
mkdirSync(resolve(dist, "share"), { recursive: true });
mkdirSync(artifacts, { recursive: true });

const tscCli = resolve(root, "node_modules/typescript/bin/tsc");
execFileSync(process.execPath, [tscCli, "-p", resolve(root, "tsconfig.json")], {
  cwd: root,
  stdio: "inherit",
  env: process.env
});

let html = readFileSync(resolve(root, "src/web/index.html"), "utf8");
html = html.replaceAll("__BUILD_ID__", buildId);
writeFileSync(resolve(dist, "index.html"), html, "utf8");
copyFileSync(resolve(root, "src/web/styles.css"), resolve(dist, "styles.css"));
cpSync(resolve(root, "src/web/fonts"), resolve(dist, "fonts"), { recursive: true });
copyFileSync(resolve(root, "corpus/poster-corpus.json"), resolve(dist, "data/poster-corpus.json"));
copyFileSync(resolve(root, "policy/evaluation-policy.json"), resolve(dist, "policy/evaluation-policy.json"));
copyFileSync(resolve(root, "policy/usage-sequence.json"), resolve(dist, "policy/usage-sequence.json"));

const outputFiles = walkFiles(dist).map((path) => {
  const relativePath = relative(dist, path).replaceAll("\\", "/");
  return {
    path: relativePath,
    bytes: statSync(path).size,
    sha256: sha256File(path)
  };
});

const typescriptVersion = JSON.parse(readFileSync(resolve(root, "node_modules/typescript/package.json"), "utf8")).version;
const manifest = {
  schema: "poster-build-manifest/v1",
  buildId,
  sourceFingerprint,
  builtAt: new Date().toISOString(),
  projectRoot: root,
  entry: {
    html: "index.html",
    script: "assets/main.js",
    styles: "styles.css",
    corpus: "data/poster-corpus.json",
    policy: "policy/evaluation-policy.json",
    sequence: "policy/usage-sequence.json"
  },
  toolchain: {
    node: process.version,
    platform: process.platform,
    arch: process.arch,
    typescript: typescriptVersion,
    compiler: "tsc",
    packageManager: "npm"
  },
  server: {
    kind: "node:http static server",
    host: policy.staticHost,
    port: policy.port,
    root: "dist",
    entryUrl: `http://${policy.staticHost}:${policy.port}/index.html`
  },
  inputs: sourceInputs.map((path) => ({
    path: relative(root, path).replaceAll("\\", "/"),
    bytes: statSync(path).size,
    sha256: sha256File(path)
  })),
  outputs: outputFiles,
  externalResources: [],
  notes: "All fonts, corpus, SVG markup, policy and runtime code are local; no online account or external site is required."
};

writeFileSync(resolve(dist, "build-manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
writeFileSync(resolve(artifacts, "build-manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
console.log(`build complete: ${buildId}; ${outputFiles.length} dist files; source fingerprint ${sourceFingerprint.slice(0, 24)}`);
