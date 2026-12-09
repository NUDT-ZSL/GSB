// 四倍规模批次：把基础批次的 30 个粘贴包确定性扩展为 120 个。
// 复制件保留同一套规则形态与期望口径；第 k 个复制件对链接再叠加 k 层整串
// 百分号编码，用于验证多次再编码归一化在规模下依然逐包一致。
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');
const SCALE = 4;

function encodeLayers(value, layers) {
  let current = value;
  for (let layer = 0; layer < layers; layer += 1) current = encodeURIComponent(current);
  return current;
}

function mutateContent(content, layers) {
  if (layers === 0 || typeof content !== 'string') return content;
  let mutated = content.replace(/(\b(?:href|src)=")([^"]*)(")/gi, (_, prefix, url, suffix) =>
    `${prefix}${encodeLayers(url, layers)}${suffix}`);
  mutated = mutated.replace(/(https?:\/\/[^\s<>"'，。；、）)】\]]+)/gi, (url) =>
    encodeLayers(url.replace(/[。，、；：]+$/, ''), layers) + (url.match(/[。，、；：]+$/)?.[0] ?? ''));
  return mutated;
}

async function main() {
  const baseBatch = JSON.parse(await readFile(join(ROOT, 'data', 'batch', 'batch.json'), 'utf8'));
  const baseCriteria = JSON.parse(await readFile(join(ROOT, 'data', 'criteria', 'acceptance-criteria.json'), 'utf8'));

  const packages = [];
  const criteriaPackages = [];
  let serial = 0;
  baseBatch.packages.forEach((basePkg, baseIndex) => {
    const baseExpectation = baseCriteria.packages[baseIndex];
    for (let copy = 0; copy < SCALE; copy += 1) {
      serial += 1;
      const newId = `PKG-4X-${String(serial).padStart(3, '0')}`;
      const clone = structuredClone(basePkg);
      clone.packageId = newId;
      clone.workOrderId = `WO-4X-${String(serial).padStart(4, '0')}`;
      clone.receivedAt = `2026-12-10T${String(8 + Math.floor(serial / 12)).padStart(2, '0')}:${String(serial % 60).padStart(2, '0')}:00+08:00`;
      clone.assetRoot = '../data/';
      clone.tags = [...(clone.tags ?? []), 'scale4-copy'];
      clone.representations = clone.representations.map((rep) => ({
        ...rep,
        content: mutateContent(rep.content, copy),
      }));
      packages.push(clone);

      const expectation = structuredClone(baseExpectation);
      expectation.packageId = newId;
      criteriaPackages.push(expectation);
    }
  });

  const scaleBatch = {
    ...baseBatch,
    batchId: `${baseBatch.batchId}-SCALE4`,
    generatedAt: '2026-12-10T12:10:00+08:00',
    assetRoot: '../data/',
    scaleFactor: SCALE,
    packages,
  };
  const scaleCriteria = {
    ...baseCriteria,
    manifestVersion: '1.0.0-scale4',
    name: '四倍规模逐表示采信口径清单',
    packages: criteriaPackages,
  };

  const outDir = join(ROOT, 'data-scale4');
  await mkdir(outDir, { recursive: true });
  await writeFile(join(outDir, 'batch.json'), JSON.stringify(scaleBatch, null, 2), 'utf8');
  await writeFile(join(outDir, 'acceptance-criteria.json'), JSON.stringify(scaleCriteria, null, 2), 'utf8');
  console.log(`[generate-scale4] packages=${packages.length} criteria=${criteriaPackages.length}`);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
