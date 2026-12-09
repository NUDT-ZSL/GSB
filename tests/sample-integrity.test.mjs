import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");

function readJson(relativePath) {
  return JSON.parse(readFileSync(join(root, relativePath), "utf8"));
}

function brailleFromMasks(masks) {
  return masks.map((mask) => String.fromCodePoint(0x2800 + (mask & 0x3f))).join("");
}

function loadBatch(directory) {
  const index = readJson(`public/data/${directory}/index.json`);
  const chunkEntries = index.chunkFiles.flatMap((file) =>
    readJson(`public/data/${directory}/${file}`).entries,
  );
  return { index, entries: [...index.initialEntries, ...chunkEntries] };
}

test("base batch contains exactly 240 entries and 60 annotations", () => {
  const { index, entries } = loadBatch("batch-240");
  assert.equal(index.entryCount, 240);
  assert.equal(index.annotationCount, 60);
  assert.equal(index.pages.length, 12);
  assert.equal(entries.length, 240);
  assert.equal(new Set(entries.map((entry) => entry.id)).size, 240);

  for (const entry of entries) {
    assert.equal(entry.cellsPerRow, 12);
    assert.equal(entry.cells.length, 12);
    assert.ok(entry.cells.every((mask) => Number.isInteger(mask) && mask >= 0 && mask <= 63));
    assert.equal(entry.braille, brailleFromMasks(entry.cells));
  }

  for (const annotation of index.annotations) {
    assert.match(annotation.hanzi, /[\u4e00-\u9fff]/);
    assert.ok(annotation.pinyin.length > 0);
    assert.ok(annotation.cells.length > 0);
    assert.ok(annotation.cells.every((mask) => mask >= 0 && mask <= 63));
    assert.equal(annotation.candidates.length, 3);
  }
});

test("scale3 batch contains exactly 720 unique entries", () => {
  const { index, entries } = loadBatch("batch-720");
  assert.equal(index.scale, "scale3-720");
  assert.equal(index.entryCount, 720);
  assert.equal(index.pages.length, 36);
  assert.equal(entries.length, 720);
  assert.equal(new Set(entries.map((entry) => entry.id)).size, 720);
});

test("IME record has 84 identifiable commit and cancel sessions", () => {
  const sequence = readJson("operations/ime-sequences.json");
  assert.equal(sequence.compositionEventCount, 84);
  assert.equal(sequence.commitCount, 60);
  assert.equal(sequence.cancelCount, 24);
  assert.equal(sequence.sessions.length, 84);
  assert.equal(new Set(sequence.sessions.map((session) => session.id)).size, 84);
  for (const session of sequence.sessions) {
    assert.ok(["commit", "cancel"].includes(session.kind));
    assert.ok(session.pinyin.length > 0);
    assert.ok(session.candidates[session.chosenIndex]);
    assert.ok(session.expectedCells.every((mask) => mask >= 0 && mask <= 63));
  }
});
