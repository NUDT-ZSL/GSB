// 生成随库交付的本地资料：剪贴板粘贴包 batch.json 与逐表示采信口径清单。
// 同时生成数据包引用的位图/站内资源镜像 PNG（确定性、无外部依赖）。
import zlib from 'node:zlib';
import { mkdir, writeFile, stat } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname as pathDirname } from 'node:path';
import { buildScenarios, canonicalizeUrl, SITE_ORIGIN, PLATFORM_PRIORITY, BATCH_ID, SHIFT, OPERATOR } from './data-scenarios.mjs';

const HERE = pathDirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');
const DATA_DIR = join(ROOT, 'data');

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  return table;
})();

function crc32(buffer) {
  let crc = 0xffffffff;
  for (const byte of buffer) crc = CRC_TABLE[(crc ^ byte) & 0xff] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const typeBuffer = Buffer.from(type, 'ascii');
  const length = Buffer.alloc(4);
  length.writeUInt32BE(data.length, 0);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([typeBuffer, data])), 0);
  return Buffer.concat([length, typeBuffer, data, crc]);
}

function makePng(width, height, paint) {
  const stride = width * 4;
  const raw = Buffer.alloc((stride + 1) * height);
  for (let y = 0; y < height; y += 1) {
    const rowStart = y * (stride + 1);
    raw[rowStart] = 0;
    for (let x = 0; x < width; x += 1) {
      const [r, g, b, a = 255] = paint(x, y, width, height);
      const offset = rowStart + 1 + x * 4;
      raw[offset] = r; raw[offset + 1] = g; raw[offset + 2] = b; raw[offset + 3] = a;
    }
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8;   // bit depth
  ihdr[9] = 6;  // RGBA
  ihdr[10] = 0; ihdr[11] = 0; ihdr[12] = 0;
  const signature = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  return Buffer.concat([
    signature,
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', zlib.deflateSync(raw, { level: 9 })),
    pngChunk('IEND', Buffer.alloc(0)),
  ]);
}

const PALETTES = {
  'corridor-light': [[245, 248, 252], [40, 90, 160], [250, 200, 60]],
  corridor: [[245, 248, 252], [40, 90, 160], [250, 200, 60]],
  hydrant: [[252, 245, 245], [180, 40, 40], [240, 240, 240]],
  bench: [[248, 244, 236], [130, 86, 40], [90, 140, 90]],
  bench2: [[248, 244, 236], [130, 86, 40], [90, 140, 90]],
  camera: [[238, 242, 248], [60, 70, 90], [200, 210, 220]],
  bin: [[240, 248, 240], [40, 120, 70], [180, 200, 180]],
  pump: [[236, 244, 250], [30, 90, 150], [120, 160, 200]],
  'pump-clip': [[236, 244, 250], [30, 90, 150], [120, 160, 200]],
  slide: [[255, 248, 235], [220, 120, 30], [60, 140, 200]],
  lamp: [[240, 244, 250], [70, 80, 100], [250, 220, 120]],
  ac: [[240, 248, 250], [50, 130, 150], [200, 230, 235]],
  tank: [[235, 245, 250], [40, 110, 170], [180, 210, 230]],
  'tank-clip': [[235, 245, 250], [40, 110, 170], [180, 210, 230]],
  'bench-clip': [[248, 244, 236], [130, 86, 40], [90, 140, 90]],
  'unknown-shot': [[245, 245, 245], [90, 90, 90], [180, 180, 180]],
};

function drawPaint(seedKey, x, y, width, height) {
  const [bg, main, accent] = PALETTES[seedKey] ?? [[240, 240, 240], [80, 80, 80], [160, 160, 160]];
  const band = Math.floor(height * 0.18);
  if (y < band) return [...main, 255];
  const horizon = Math.floor(height * 0.62);
  if (y > horizon) {
    const t = (y - horizon) / (height - horizon);
    return [Math.round(bg[0] * (1 - t) + accent[0] * t), Math.round(bg[1] * (1 - t) + accent[1] * t), Math.round(bg[2] * (1 - t) + accent[2] * t), 255];
  }
  // deterministic "equipment" rectangles and a sun/light circle
  const blockW = width * 0.22;
  const blockH = height * 0.3;
  const bx = Math.floor(width * 0.12);
  const by = horizon - blockH;
  if (x >= bx && x <= bx + blockW && y >= by && y <= horizon) return [...main, 255];
  const cx = width * 0.78;
  const cy = height * 0.3;
  const radius = height * 0.12;
  if ((x - cx) ** 2 + (y - cy) ** 2 <= radius * radius) return [...accent, 255];
  const gridX = Math.floor(x / 24) % 2 === 0;
  const gridY = Math.floor(y / 24) % 2 === 0;
  const shade = gridX && gridY ? 10 : 0;
  return [bg[0] - shade, bg[1] - shade, bg[2] - shade, 255];
}

async function writePngAsset(spec) {
  const target = join(DATA_DIR, spec.path);
  await mkdir(dirname(target), { recursive: true });
  const png = makePng(spec.width ?? 480, spec.height ?? 300, (x, y, w, h) => drawPaint(spec.draw, x, y, w, h));
  await writeFile(target, png);
  return { path: spec.path, sizeBytes: png.length };
}

function baseForExpectation(raw) {
  return /^[a-z][a-z0-9+.-]*:\/\//i.test(raw) ? raw : `${SITE_ORIGIN}/`;
}

async function main() {
  const scenarios = buildScenarios();
  const assetSize = new Map();
  for (const scenario of scenarios) {
    for (const asset of scenario.assets ?? []) {
      const written = await writePngAsset(asset);
      assetSize.set(written.path, written.sizeBytes);
    }
  }

  const packages = scenarios.map((scenario) => {
    const resourceMirror = {};
    for (const image of scenario.imageExpectations ?? []) {
      if (image.mirrorPath) {
        resourceMirror[canonicalizeUrl(image.raw, `${SITE_ORIGIN}/`)] = image.mirrorPath;
      }
    }
    for (const link of scenario.linkExpectations ?? []) {
      if (link.mirrorPath) {
        resourceMirror[canonicalizeUrl(link.raw, baseForExpectation(link.raw))] = link.mirrorPath;
      }
    }
    const representations = scenario.reps.map((rep) => {
      const copy = { ...rep };
      if (copy.kind === 'bitmap' && copy.localPath && assetSize.has(copy.localPath)) {
        copy.sizeBytes = assetSize.get(copy.localPath);
      }
      return copy;
    });
    const pkg = {
      packageId: scenario.id,
      workOrderId: scenario.workOrderId,
      receivedAt: scenario.receivedAt,
      source: scenario.source,
      assetRoot: '../',
      representations,
      ...(Object.keys(resourceMirror).length > 0 ? { resourceMirror } : {}),
      tags: scenario.tags ?? [],
      title: scenario.title,
    };
    return pkg;
  });

  const criteriaPackages = scenarios.map((scenario) => {
    const selectedRep = scenario.reps.find((rep) => rep.id === scenario.expect.selectedRep);
    return {
      packageId: scenario.id,
      legal: scenario.expect.legal,
      verdict: scenario.expect.verdict,
      selectedRepresentationId: scenario.expect.selectedRep,
      selectedMimeType: selectedRep?.mimeType ?? null,
      sourceDeclared: scenario.expect.sourceDeclared,
      ...(scenario.expect.fields ? { fields: scenario.expect.fields } : {}),
      expectedLinks: (scenario.linkExpectations ?? []).map((link) => ({
        canonical: canonicalizeUrl(link.raw, baseForExpectation(link.raw)),
        kind: link.kind,
        tag: link.tag,
      })),
      expectedImages: (scenario.imageExpectations ?? []).map((image) => ({
        canonical: canonicalizeUrl(image.raw, `${SITE_ORIGIN}/`),
        kind: image.kind ?? 'internal',
        tag: 'img',
      })),
      ...(scenario.expect.contradictionFields ? { expectedContradictionFields: scenario.expect.contradictionFields } : {}),
      ...(scenario.expect.landing ? { landing: scenario.expect.landing } : { landing: null }),
      scenarioTitle: scenario.title,
    };
  });

  const batch = {
    batchId: BATCH_ID,
    shift: SHIFT,
    operator: OPERATOR,
    generatedAt: '2026-12-10T11:59:00+08:00',
    siteOrigin: SITE_ORIGIN,
    platformPriority: PLATFORM_PRIORITY,
    assetRoot: '../',
    packages,
  };
  const criteria = {
    manifestVersion: '1.0.0',
    ruleVersion: 'clip-rep-priority-2026-12-v1',
    name: '本班次逐表示采信口径清单（本地资料）',
    siteOrigin: SITE_ORIGIN,
    platformPriority: PLATFORM_PRIORITY,
    packages: criteriaPackages,
  };

  const cleanIds = new Set(scenarios.filter((s) => s.expect.verdict === 'accept').map((s) => s.id));
  const cleanBatch = { ...batch, batchId: `${BATCH_ID}-CLEAN`, packages: packages.filter((p) => cleanIds.has(p.packageId)) };
  const cleanCriteria = { ...criteria, name: '合法粘贴包口径清单（净批）', packages: criteriaPackages.filter((p) => cleanIds.has(p.packageId)) };

  const writes = [
    [join(DATA_DIR, 'batch', 'batch.json'), JSON.stringify(batch, null, 2)],
    [join(DATA_DIR, 'criteria', 'acceptance-criteria.json'), JSON.stringify(criteria, null, 2)],
    [join(DATA_DIR, 'batch-clean', 'batch-clean.json'), JSON.stringify(cleanBatch, null, 2)],
    [join(DATA_DIR, 'criteria', 'criteria-clean.json'), JSON.stringify(cleanCriteria, null, 2)],
  ];
  for (const [target, content] of writes) {
    await mkdir(dirname(target), { recursive: true });
    await writeFile(target, content, 'utf8');
  }

  // eslint-disable-next-line no-console
  console.log(`[build-data] scenarios=${scenarios.length} accept=${scenarios.filter((s) => s.expect.verdict === 'accept').length} reject=${scenarios.filter((s) => s.expect.verdict === 'reject').length} assets=${assetSize.size}`);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
