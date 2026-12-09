import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { readFile, writeFile, readdir, stat, mkdir, copyFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { writeGeneratedData } from "./generate-data";
import { DATA_SEED } from "../src/data/fixture";

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const distRoot = path.join(projectRoot, "dist");

async function listFiles(root: string): Promise<string[]> {
  const entries = await readdir(root, { withFileTypes: true });
  const files: string[] = [];
  for (const entry of entries) {
    const absolute = path.join(root, entry.name);
    if (entry.isDirectory()) {
      files.push(...(await listFiles(absolute)));
    } else if (entry.isFile()) {
      files.push(absolute);
    }
  }
  return files;
}

async function hashFiles(paths: string[], baseRoot: string): Promise<{ hash: string; files: Array<{ path: string; sha256: string; bytes: number }> }> {
  const hash = createHash("sha256");
  const files: Array<{ path: string; sha256: string; bytes: number }> = [];
  const sorted = [...paths].sort((a, b) => path.relative(baseRoot, a).localeCompare(path.relative(baseRoot, b)));
  for (const absolute of sorted) {
    const buffer = await readFile(absolute);
    const relative = path.relative(baseRoot, absolute).split(path.sep).join("/");
    const sha256 = createHash("sha256").update(buffer).digest("hex");
    hash.update(relative);
    hash.update(sha256);
    files.push({ path: relative, sha256, bytes: buffer.length });
  }
  return { hash: hash.digest("hex"), files };
}

async function main(): Promise<void> {
  await writeGeneratedData();

  const sourceInputPaths = [
    path.join(projectRoot, "index.html"),
    path.join(projectRoot, "vite.config.ts"),
    path.join(projectRoot, "tsconfig.json"),
    path.join(projectRoot, "config", "observation-profiles.json"),
    ...(await listFiles(path.join(projectRoot, "src"))).filter((file) => !file.endsWith("build-info.generated.ts")),
    ...(await listFiles(path.join(projectRoot, "public", "data")))
  ];
  const sourceFingerprint = (await hashFiles(sourceInputPaths, projectRoot)).hash;
  const buildId = `SC-${sourceFingerprint.slice(0, 12)}`;

  const generatedBuildInfo = `// 由 scripts/build.ts 自动生成，请勿手改。\nexport const BUILD_ID = ${JSON.stringify(buildId)};\nexport const SOURCE_FINGERPRINT = ${JSON.stringify(sourceFingerprint)};\nexport const DATA_SEED = ${DATA_SEED};\nexport const GENERATED_AT = ${JSON.stringify(new Date().toISOString())};\n`;
  await writeFile(path.join(projectRoot, "src", "build-info.generated.ts"), generatedBuildInfo, "utf8");

  const tscBin = path.join(projectRoot, "node_modules", "typescript", "bin", "tsc");
  execFileSync(process.execPath, [tscBin, "--noEmit"], { cwd: projectRoot, stdio: "inherit" });

  const viteBin = path.join(projectRoot, "node_modules", "vite", "bin", "vite.js");
  execFileSync(process.execPath, [viteBin, "build"], { cwd: projectRoot, stdio: "inherit" });

  await mkdir(path.join(distRoot, "config"), { recursive: true });
  await copyFile(
    path.join(projectRoot, "config", "observation-profiles.json"),
    path.join(distRoot, "config", "observation-profiles.json")
  );

  const distFiles = (await listFiles(distRoot)).filter((file) => path.basename(file) !== "build-info.json");
  const artifactHashed = await hashFiles(distFiles, distRoot);
  const vitePackage = JSON.parse(await readFile(path.join(projectRoot, "node_modules", "vite", "package.json"), "utf8")) as {
    version: string;
  };

  const buildInfo = {
    schema: "sorting-build-info/v1",
    buildId,
    sourceFingerprint,
    artifactFingerprint: artifactHashed.hash,
    seed: DATA_SEED,
    builtAt: new Date().toISOString(),
    node: process.version,
    vite: vitePackage.version,
    hosting: {
      sourceDirectory: "dist",
      entryDocument: "index.html",
      server: "scripts/server.ts",
      baseUrlPath: "/"
    },
    files: artifactHashed.files
  };
  await writeFile(path.join(distRoot, "build-info.json"), JSON.stringify(buildInfo, null, 2), "utf8");

  console.log(
    JSON.stringify(
      {
        ok: true,
        buildId,
        sourceFingerprint,
        artifactFingerprint: buildInfo.artifactFingerprint,
        distFiles: artifactHashed.files.length,
        distBytes: artifactHashed.files.reduce((sum, file) => sum + file.bytes, 0),
        buildInfo: "dist/build-info.json"
      },
      null,
      2
    )
  );
}

main().catch((error: unknown) => {
  console.error(error);
  process.exitCode = 1;
});
