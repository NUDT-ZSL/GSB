import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

const root = process.cwd();
const distDir = path.join(root, "dist");
const manifestPath = path.join(distDir, "build-manifest.json");

function walk(directory) {
  const entries = fs.readdirSync(directory, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const fullPath = path.join(directory, entry.name);
    if (entry.isDirectory()) files.push(...walk(fullPath));
    else files.push(fullPath);
  }
  return files;
}

if (!fs.existsSync(distDir)) {
  throw new Error("dist does not exist; run vite build first");
}

const files = walk(distDir)
  .filter((file) => path.resolve(file) !== manifestPath)
  .map((file) => {
    const buffer = fs.readFileSync(file);
    return {
      path: path.relative(distDir, file).split(path.sep).join("/"),
      bytes: buffer.length,
      sha256: crypto.createHash("sha256").update(buffer).digest("hex"),
    };
  })
  .sort((left, right) => left.path.localeCompare(right.path));

const aggregate = crypto.createHash("sha256")
  .update(files.map((file) => `${file.path}:${file.sha256}`).join("\n"))
  .digest("hex");

const manifest = {
  schema: "tea-kiosk-build-manifest-v1",
  recordId: "reczz28jRcwA5L31",
  buildId: `tea-kiosk-${aggregate.slice(0, 12)}`,
  builtAt: new Date().toISOString(),
  sourceRoot: root,
  fileCount: files.length,
  totalBytes: files.reduce((sum, file) => sum + file.bytes, 0),
  aggregateSha256: aggregate,
  files,
};

fs.writeFileSync(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
console.log(`build manifest ${manifest.buildId}: ${files.length} files, ${manifest.totalBytes} bytes`);
