import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";

const root = process.cwd();
const publicDir = path.join(root, "public");
const dataRoot = path.join(publicDir, "data");
const REVISION = "GSB-BRAILLE-BATCH-20261210-r1-RECHECK";

const SCALES = [
  { key: "empty", label: "空版面", pages: 1, rowsPerPage: 0 },
  { key: "single", label: "单页", pages: 1, rowsPerPage: 20 },
  { key: "p600", label: "约600页", pages: 600, rowsPerPage: 24 },
  { key: "scale3", label: "约3倍扩展(1800页)", pages: 1800, rowsPerPage: 24 },
];

function sha256(value) {
  return crypto.createHash("sha256").update(value).digest("hex");
}

function hashSeed(text) {
  return Number.parseInt(sha256(text).slice(0, 8), 16) >>> 0;
}

function mulberry32(seed) {
  let state = seed >>> 0;
  return function next() {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function pad4(value) {
  return String(value).padStart(4, "0");
}

function revisionFor(scaleKey, pageNo, rand) {
  if (scaleKey === "empty" && pageNo === 1) return "rev-empty-0001-0790";
  const suffix = sha256(`${REVISION}|${scaleKey}|${pageNo}`).slice(0, 4);
  return `rev-${scaleKey}-${pad4(pageNo)}-${suffix}`;
}

function makeRow(scaleKey, pageNo, rowNo, rand) {
  const masks = Array.from({ length: 24 }, () => Math.floor(rand() * 64));
  const braille = masks.map((mask) => String.fromCodePoint(0x2800 + mask)).join("");
  const pageId = `P-${pad4(pageNo)}`;
  const rowId = `R-${scaleKey}-${pad4(pageNo)}-${String(rowNo).padStart(2, "0")}`;
  const resourceId = `BR-RES-${scaleKey.toUpperCase()}-${pad4(pageNo)}-${String(rowNo).padStart(2, "0")}`;
  return {
    id: rowId,
    rowIndex: rowNo - 1,
    cellCount: 24,
    dotCountPerCell: 6,
    cells: masks,
    braille,
    brailleResourceId: resourceId,
    text: `排版员复核样本：${scaleKey} ${pageId} 第${rowNo}行；盲文文字资源 ${resourceId}`,
    signature: `${rowId}|${masks.join(".")}|${braille}`,
  };
}

function writeJson(filePath, value) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

const manifestScales = [];
const fingerprintParts = [];

for (const scale of SCALES) {
  const scaleDir = path.join(dataRoot, scale.key);
  const pagesDir = path.join(scaleDir, "pages");
  fs.rmSync(scaleDir, { recursive: true, force: true });
  fs.mkdirSync(pagesDir, { recursive: true });

  const rand = mulberry32(hashSeed(`${REVISION}:${scale.key}`));
  const pageIndex = [];
  const fullPages = [];
  let totalRows = 0;
  let batchBytes = 0;

  for (let pageNo = 1; pageNo <= scale.pages; pageNo += 1) {
    const pageId = `P-${pad4(pageNo)}`;
    const revision = revisionFor(scale.key, pageNo, rand);
    const rows = Array.from({ length: scale.rowsPerPage }, (_, index) =>
      makeRow(scale.key, pageNo, index + 1, rand),
    );
    totalRows += rows.length;
    const page = {
      schema: "gsb-braille-page/v1",
      scale: scale.key,
      pageId,
      pageNo,
      revision,
      rowCount: rows.length,
      rows,
    };
    const pagePath = path.join(pagesDir, `${pageId}.json`);
    const pageText = JSON.stringify(page, null, 2) + "\n";
    fs.writeFileSync(pagePath, pageText, "utf8");
    batchBytes += Buffer.byteLength(pageText, "utf8");
    fingerprintParts.push(`${path.relative(root, pagePath)}:${sha256(pageText)}`);
    pageIndex.push({ pageId, pageNo, revision, rowCount: rows.length });
    fullPages.push(page);
  }

  const index = {
    schema: "gsb-braille-data-index/v1",
    revision: REVISION,
    scale: scale.key,
    label: scale.label,
    pageCount: scale.pages,
    totalRows,
    pages: pageIndex,
  };
  const indexText = JSON.stringify(index);
  const indexPath = path.join(scaleDir, "index.json");
  fs.writeFileSync(indexPath, indexText, "utf8");
  batchBytes += Buffer.byteLength(indexText, "utf8");
  fingerprintParts.push(`${path.relative(root, indexPath)}:${sha256(indexText)}`);

  const full = {
    schema: "gsb-braille-full/v1",
    revision: REVISION,
    scale: scale.key,
    pageCount: scale.pages,
    totalRows,
    pages: fullPages,
  };
  fs.writeFileSync(path.join(scaleDir, "full.json"), JSON.stringify(full), "utf8");

  const batchSha = sha256(
    pageIndex
      .map((item) => `${item.pageId}:${item.revision}:${item.rowCount}`)
      .join("|") + `|${totalRows}|${batchBytes}`,
  );
  manifestScales.push({
    key: scale.key,
    label: scale.label,
    pageCount: scale.pages,
    totalRows,
    batchBytes,
    batchSha256: batchSha,
  });
  console.log(
    `[data] ${scale.key.padEnd(7)} pages=${String(scale.pages).padStart(4)} rows=${String(totalRows).padStart(5)} batch=${(batchBytes / 1024).toFixed(1)} KiB`,
  );
}

const manifest = {
  schema: "gsb-braille-data-manifest/v1",
  revision: REVISION,
  generatedAt: new Date().toISOString(),
  scales: manifestScales,
  dataFingerprint: sha256(fingerprintParts.sort().join("\n")),
};
writeJson(path.join(dataRoot, "data-manifest.json"), manifest);
console.log(`[data] manifest -> public/data/data-manifest.json revision=${REVISION}`);
