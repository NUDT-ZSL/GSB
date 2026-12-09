import { createHash } from "node:crypto";
import { mkdirSync, writeFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
const DATA_ROOT = join(ROOT, "public", "data");
const OPS_DIR = join(ROOT, "operations");

const PAGE_SIZE = 20;
const CELLS_PER_ROW = 12;
const INITIAL_COUNT = 24;
const CHUNK_SIZE = 60;

const LETTER_MASKS = {
  a: 1, b: 3, c: 9, d: 25, e: 17, f: 11, g: 27, h: 19, i: 10, j: 26,
  k: 5, l: 7, m: 13, n: 29, o: 21, p: 15, q: 31, r: 23, s: 14, t: 30,
  u: 37, v: 39, w: 58, x: 45, y: 61, z: 53,
};

const ANNOTATION_WORDS = [
  ["盲文", "mang wen"],
  ["排版", "pai ban"],
  ["校次", "xiao ci"],
  ["点校", "dian xiao"],
  ["点位", "dian wei"],
  ["点阵", "dian zhen"],
  ["注音", "zhu yin"],
  ["符号", "fu hao"],
  ["字体", "zi ti"],
  ["图例", "tu li"],
  ["分页", "fen ye"],
  ["预览", "yu lan"],
  ["版面", "ban mian"],
  ["行号", "hang hao"],
  ["页码", "ye ma"],
  ["修订", "xiu ding"],
  ["校对", "jiao dui"],
  ["出版", "chu ban"],
  ["机构", "ji gou"],
  ["网络", "wang luo"],
  ["缓存", "huan cun"],
  ["延迟", "yan chi"],
  ["组合", "zu he"],
  ["候选", "hou xuan"],
  ["取消", "qu xiao"],
  ["上屏", "shang ping"],
  ["刷新", "shua xin"],
  ["布局", "bu ju"],
  ["偏移", "pian yi"],
  ["滚动", "gun dong"],
  ["输入", "shu ru"],
  ["键盘", "jian pan"],
  ["光标", "guang biao"],
  ["焦点", "jiao dian"],
  ["事件", "shi jian"],
  ["帧时", "zhen shi"],
  ["渲染", "xuan ran"],
  ["采样", "cai yang"],
  ["观测", "guan ce"],
  ["时序", "shi xu"],
  ["资源", "zi yuan"],
  ["请求", "qing qiu"],
  ["带宽", "dai kuan"],
  ["时延", "shi yan"],
  ["冷启", "leng qi"],
  ["热缓", "re huan"],
  ["节流", "jie liu"],
  ["视口", "shi kou"],
  ["像素", "xiang su"],
  ["对比", "dui bi"],
  ["缩排", "suo pai"],
  ["缩进", "suo jin"],
  ["行距", "hang ju"],
  ["对齐", "dui qi"],
  ["栅格", "shan ge"],
  ["单元", "dan yuan"],
  ["圆点", "yuan dian"],
  ["校样", "jiao yang"],
  ["交付", "jiao fu"],
  ["摸读", "mo du"],
];

const EXTRA_TOPICS = [
  "点位核对", "分页复核", "字体检查", "图例校对", "滚动定位",
  "修订标记", "页码衔接", "行距调整", "缩进对齐", "高对比检查",
  "候选确认", "组合取消", "首屏时序", "资源归属", "布局稳定性",
];

function encodePinyin(pinyin) {
  const masks = [];
  for (const char of pinyin.toLowerCase()) {
    const mask = LETTER_MASKS[char];
    if (mask !== undefined) masks.push(mask);
  }
  return masks;
}

function mulberry32(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let value = Math.imul(state ^ (state >>> 15), 1 | state);
    value = (value + Math.imul(value ^ (value >>> 7), 61 | value)) ^ value;
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

function writeJson(path, value) {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

function sha256File(path) {
  return createHash("sha256").update(readFileSyncSafe(path)).digest("hex");
}

import { readFileSync as readFileSyncSafe } from "node:fs";

function writeChecksums(directory) {
  const files = readdirSync(directory)
    .filter((name) => name.endsWith(".json"))
    .sort();
  const lines = files.map((name) => {
    const path = join(directory, name);
    return `${sha256File(path)}  ${name}`;
  });
  writeFileSync(join(directory, "SHA256SUMS"), `${lines.join("\n")}\n`, "utf8");
}

function buildAnnotations() {
  return ANNOTATION_WORDS.map(([hanzi, pinyin], index) => {
    const id = `A${String(index + 1).padStart(3, "0")}`;
    const rowId = `E${String(index + 1).padStart(3, "0")}`;
    return {
      id,
      rowId,
      hanzi,
      pinyin,
      candidates: [hanzi, `${hanzi}（候选二）`, `${pinyin.replaceAll(" ", "")}（候选三）`],
      chosenIndex: 0,
      cells: encodePinyin(pinyin),
    };
  });
}

function buildEntries(annotations) {
  const random = mulberry32(0x47534232);
  const entries = [];
  for (let index = 0; index < 240; index += 1) {
    const number = index + 1;
    const annotation = number <= annotations.length ? annotations[index] : null;
    const topic = annotation?.hanzi ?? EXTRA_TOPICS[(number - 1) % EXTRA_TOPICS.length];
    const pageNumber = Math.ceil(number / PAGE_SIZE);
    const rowInPage = ((number - 1) % PAGE_SIZE) + 1;
    const cells = Array.from({ length: CELLS_PER_ROW }, () => Math.floor(random() * 64));
    entries.push({
      id: `E${String(number).padStart(3, "0")}`,
      order: number,
      pageId: `P${String(pageNumber).padStart(2, "0")}`,
      pageNumber,
      rowInPage,
      title: `${topic} · 校次条目 ${String(number).padStart(3, "0")}`,
      sourceText: `第 ${String(number).padStart(3, "0")} 行｜${topic}｜请逐格核对六点盲文、中文注音与分页提示。`,
      cellsPerRow: CELLS_PER_ROW,
      cells,
      braille: cells.map((mask) => String.fromCodePoint(0x2800 + mask)).join(""),
      annotationId: annotation?.id ?? null,
      revisionCode: `R${String(((number - 1) % 9) + 1).padStart(2, "0")}`,
      proofState: number % 17 === 0 ? "reviewing" : "pending",
    });
  }
  return entries;
}

function buildPages(entries) {
  const totalPages = Math.ceil(entries.length / PAGE_SIZE);
  return Array.from({ length: totalPages }, (_, pageIndex) => {
    const pageNumber = pageIndex + 1;
    const startOrder = pageIndex * PAGE_SIZE + 1;
    const endOrder = Math.min(entries.length, (pageIndex + 1) * PAGE_SIZE);
    return {
      pageId: `P${String(pageNumber).padStart(2, "0")}`,
      pageNumber,
      totalPages,
      startOrder,
      endOrder,
      hint: `第 ${pageNumber}/${totalPages} 页 · 条目 ${String(startOrder).padStart(3, "0")}–${String(endOrder).padStart(3, "0")}`,
    };
  });
}

function writeBatch({ directory, batchId, revision, scale, entries, annotations, pages }) {
  mkdirSync(join(directory, "chunks"), { recursive: true });
  const initialEntries = entries.slice(0, INITIAL_COUNT);
  const chunkFiles = [];
  let chunkIndex = 0;
  for (let start = INITIAL_COUNT; start < entries.length; start += CHUNK_SIZE) {
    const chunkEntries = entries.slice(start, start + CHUNK_SIZE);
    const fileName = `rows-${String(chunkIndex).padStart(3, "0")}.json`;
    writeJson(join(directory, "chunks", fileName), {
      schema: "gsb-braille-entry-chunk/v1",
      batchId,
      chunkIndex,
      startOrder: start + 1,
      endOrder: start + chunkEntries.length,
      entries: chunkEntries,
    });
    chunkFiles.push(`chunks/${fileName}`);
    chunkIndex += 1;
  }
  const index = {
    schema: "gsb-braille-batch/v1",
    batchId,
    dataRevision: revision,
    generatedAt: "2026-12-10T08:00:00+08:00",
    scale,
    entryCount: entries.length,
    annotationCount: annotations.length,
    cellsPerRow: CELLS_PER_ROW,
    pageSize: PAGE_SIZE,
    pages,
    annotations,
    initialEntries,
    chunkFiles,
    counts: { entries: entries.length, annotations: annotations.length, pages: pages.length },
  };
  writeJson(join(directory, "index.json"), index);
  writeChecksums(directory);
  return index;
}

function buildSequence(annotations) {
  const sessions = [];
  annotations.forEach((annotation, index) => {
    sessions.push({
      id: `IME-C${String(index + 1).padStart(3, "0")}`,
      kind: "commit",
      annotationId: annotation.id,
      rowId: "E001",
      pinyin: annotation.pinyin.replaceAll(/\s+/g, ""),
      candidates: annotation.candidates,
      chosenIndex: annotation.chosenIndex,
      expectedCells: annotation.cells,
      strokeIntervalMs: 16 + (index % 5) * 4,
      candidateDwellMs: 64 + (index % 7) * 10,
      gapBeforeMs: 18 + (index % 3) * 6,
    });
  });
  annotations.slice(0, 24).forEach((annotation, index) => {
    sessions.push({
      id: `IME-X${String(index + 1).padStart(3, "0")}`,
      kind: "cancel",
      annotationId: annotation.id,
      rowId: "E001",
      pinyin: annotation.pinyin.replaceAll(/\s+/g, ""),
      candidates: annotation.candidates,
      chosenIndex: annotation.chosenIndex,
      expectedCells: annotation.cells,
      strokeIntervalMs: 18 + (index % 4) * 5,
      candidateDwellMs: 42 + (index % 5) * 8,
      gapBeforeMs: 22,
    });
  });
  return {
    schema: "gsb-ime-sequence/v1",
    sequenceId: "braille-proof-ime-240-60-v1",
    recordedAt: "2026-12-10T08:10:00+08:00",
    source: "本地中文输入法组合、候选选择与取消序列记录（确定性回放样例）",
    targetRowId: "E001",
    compositionEventCount: sessions.length,
    commitCount: sessions.filter((session) => session.kind === "commit").length,
    cancelCount: sessions.filter((session) => session.kind === "cancel").length,
    sessions,
  };
}

function buildScale3(baseEntries) {
  const scaled = [];
  for (let copy = 0; copy < 3; copy += 1) {
    for (const entry of baseEntries) {
      const order = scaled.length + 1;
      const pageNumber = Math.ceil(order / PAGE_SIZE);
      const rowInPage = ((order - 1) % PAGE_SIZE) + 1;
      scaled.push({
        ...entry,
        id: copy === 0 ? entry.id : `${entry.id}-C${copy + 1}`,
        sourceEntryId: entry.id,
        copyIndex: copy,
        order,
        pageId: `P${String(pageNumber).padStart(2, "0")}`,
        pageNumber,
        rowInPage,
      });
    }
  }
  return scaled;
}

function main() {
  mkdirSync(OPS_DIR, { recursive: true });
  const annotations = buildAnnotations();
  const entries = buildEntries(annotations);
  const basePages = buildPages(entries);
  const baseIndex = writeBatch({
    directory: join(DATA_ROOT, "batch-240"),
    batchId: "BRAILLE-PROOF-240-60",
    revision: "sample-240-60-v1",
    scale: "base-240",
    entries,
    annotations,
    pages: basePages,
  });

  const scaleEntries = buildScale3(entries);
  const scalePages = buildPages(scaleEntries);
  const scaleIndex = writeBatch({
    directory: join(DATA_ROOT, "batch-720"),
    batchId: "BRAILLE-PROOF-720-x3",
    revision: "sample-240-60-x3-v1",
    scale: "scale3-720",
    entries: scaleEntries,
    annotations,
    pages: scalePages,
  });

  const sequence = buildSequence(annotations);
  writeJson(join(OPS_DIR, "ime-sequences.json"), sequence);
  writeFileSync(
    join(OPS_DIR, "ime-sequence.txt"),
    [
      "# 盲文校次 IME 组合/候选/取消序列（由 scripts/generate-sample.mjs 生成）",
      `# sequence=${sequence.sequenceId} sessions=${sequence.compositionEventCount} commit=${sequence.commitCount} cancel=${sequence.cancelCount}`,
      "# 每个 COMMIT 会话：compositionstart -> 逐字母 compositionupdate -> 候选条显示 -> 选择首选 -> compositionend/input 上屏。",
      "# 每个 CANCEL 会话：compositionstart -> 逐字母 compositionupdate -> 候选条显示 -> Esc/取消 -> compositionend(空) -> 恢复 E001 基线点阵。",
      "# 回放期间固定当前点校行 E001，不切换行、不冻结滚动、不隐藏图例。",
      "",
      ...sequence.sessions.map((session) => `${session.id} | ${session.kind} | ${session.annotationId} | pinyin=${session.pinyin} | chosen=${session.candidates[session.chosenIndex]}`),
      "",
    ].join("\n"),
    "utf8",
  );

  const manifest = {
    schema: "gsb-sample-manifest/v1",
    generatedAt: "2026-12-10T08:00:00+08:00",
    base: { directory: "batch-240", entries: baseIndex.entryCount, annotations: baseIndex.annotationCount, pages: baseIndex.counts.pages },
    scale3: { directory: "batch-720", entries: scaleIndex.entryCount, annotations: scaleIndex.annotationCount, pages: scaleIndex.counts.pages },
    sequence: { file: "operations/ime-sequences.json", sessions: sequence.compositionEventCount },
  };
  writeJson(join(DATA_ROOT, "sample-manifest.json"), manifest);
  console.log(`[sample] base=${baseIndex.entryCount} entries / ${baseIndex.annotationCount} annotations / ${baseIndex.counts.pages} pages`);
  console.log(`[sample] scale3=${scaleIndex.entryCount} entries / ${scaleIndex.counts.pages} pages`);
  console.log(`[sample] ime sessions=${sequence.compositionEventCount} (commit=${sequence.commitCount}, cancel=${sequence.cancelCount})`);
  console.log(`[sample] ${relative(ROOT, DATA_ROOT)} and ${relative(ROOT, OPS_DIR)}`);
}

main();
