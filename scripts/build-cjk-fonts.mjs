import { spawnSync } from "node:child_process";
import { mkdir, readFile, readdir, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const UI_SOURCES = [
  "index.html",
  ...(await listFiles(path.join(ROOT, "src")))
    .filter((file) => /\.(ts|css)$/.test(file))
    .map((file) => path.relative(ROOT, file))
];
const CONTENT_SOURCES = ["content/curation.json", "scripts/generate-content.mjs"];
const EXTRA = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
  + "！？，。；：、“”‘’（）《》〈〉·—…￥%+−×÷≤≥→←↑↓◇⌁×";

const readSources = async (files) => (
  await Promise.all(files.map((file) => readFile(path.join(ROOT, file), "utf8")))
).join("\n");
const serifText = await readSources([...UI_SOURCES, ...CONTENT_SOURCES]) + EXTRA;
const sansText = await readSources(UI_SOURCES) + EXTRA;
const serifTextFile = path.join(ROOT, ".font-glyphs-serif.txt");
const sansTextFile = path.join(ROOT, ".font-glyphs-sans.txt");
await writeFile(serifTextFile, [...new Set([...serifText])].join(""), "utf8");
await writeFile(sansTextFile, [...new Set([...sansText])].join(""), "utf8");
await mkdir(path.join(ROOT, "src", "fonts"), { recursive: true });

const fonts = [
  {
    input: process.env.EXHIBIT_SERIF_FONT ?? "/home/liang/.local/share/fonts/NotoSerifSC.ttf",
    output: path.join(ROOT, "src", "fonts", "exhibit-serif.woff2"),
    textFile: serifTextFile
  },
  {
    input: process.env.EXHIBIT_SANS_FONT ?? "/home/liang/.local/share/fonts/NotoSansSC.ttf",
    output: path.join(ROOT, "src", "fonts", "exhibit-sans.woff2"),
    textFile: sansTextFile
  }
];

for (const font of fonts) {
  const result = spawnSync(
    process.env.PYFTSUBSET ?? "pyftsubset",
    [
      font.input,
      `--text-file=${font.textFile}`,
      "--flavor=woff2",
      `--output-file=${font.output}`,
      "--layout-features=kern,liga",
      "--no-hinting",
      "--name-IDs=*"
    ],
    { stdio: "inherit" }
  );
  if (result.status !== 0) throw new Error(`Font subsetting failed: ${font.input}`);
  console.log(`Subset font: ${path.relative(ROOT, font.output)}`);
}

await rm(serifTextFile, { force: true });
await rm(sansTextFile, { force: true });

async function listFiles(directory) {
  const entries = await readdir(directory, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const fullPath = path.join(directory, entry.name);
    if (entry.isDirectory()) files.push(...await listFiles(fullPath));
    else files.push(fullPath);
  }
  return files;
}
