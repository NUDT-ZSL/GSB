import { createHash } from 'node:crypto';
import { mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const publicDir = join(root, 'public');
const materialsDir = join(publicDir, 'data', 'materials');
const revisionsDir = join(publicDir, 'data', 'revisions');
const generatedDir = join(root, 'src', 'generated');

const categoryOrder = ['metal', 'wood', 'concrete', 'glass', 'plastic', 'brick'];
const categories = {
  metal: '金属',
  wood: '木材',
  concrete: '混凝土',
  glass: '玻璃',
  plastic: '塑料',
  brick: '砖石',
};

const imageKeys = {
  metal: 'metal',
  wood: 'wood',
  concrete: 'concrete',
  glass: 'glass',
  plastic: 'plastic',
  brick: 'brick',
};

const imageOrder = ['metal', 'wood', 'concrete', 'glass', 'plastic', 'brick'];
const imageVersions = {};

for (const key of imageOrder) {
  const bytes = await readFile(join(publicDir, 'images', `${key}.svg`));
  imageVersions[key] = createHash('sha1').update(bytes).digest('hex').slice(0, 10);
}

const imageUrl = (key, versionKey = key) =>
  `/images/${key}.svg?v=${imageVersions[versionKey] ?? imageVersions[key]}`;

const definitions = [
  ['m01', '钢-001', '热轧钢板', 'metal', ['1200×2400×12', '1500×3000×10'], 38, '张', 'A2 堆场', '板面平整，边角有轻微氧化，可二次切割。'],
  ['m02', '钢-002', '焊接工字钢', 'metal', ['200×100×40', '300×150×45'], 16, '根', 'B1 钢构区', '拆除梁体，焊缝完整，需复核直线度。'],
  ['m03', '钢-003', '幕墙铝型材', 'metal', ['80×40×2.0'], 124, '支', 'A1 室内仓', '阳极氧化表层，按捆出库。'],
  ['m04', '钢-004', '无缝钢管', 'metal', ['Ø48×3.0', 'Ø60×3.5'], 73, '根', 'B2 管材区', '原脚手架管改制，壁厚已抽检。'],
  ['m05', '钢-005', '不锈钢板', 'metal', ['1200×2400×3'], 9, '张', 'A2 堆场', '304 材质，表面有安装孔。'],
  ['m06', '钢-006', '螺纹钢筋', 'metal', ['Ø12×9000'], 210, '根', 'C1 长料区', '截断料，按实际长度分级。'],
  ['m07', '钢-007', '铝合金板', 'metal', ['1500×3000×2.5'], 21, '张', 'A1 室内仓', '吊顶拆板，背面涂层完好。'],

  ['m08', '木-001', '松木建筑模板', 'wood', ['2400×1220×18'], 46, '张', 'D1 木料棚', '周转 3 次，板面可用率约 80%。'],
  ['m09', '木-002', '覆膜多层板', 'wood', ['2400×1220×15'], 31, '张', 'D1 木料棚', '边角裁切整齐，适合临建围挡。'],
  ['m10', '木-003', '防腐木方', 'wood', ['1800×900×25'], 58, '件', 'D2 室外区', '表面脱色，结构强度保留。'],
  ['m11', '木-004', '旧建筑木梁', 'wood', ['120×120×4000'], 12, '根', 'D2 室外区', '老料，纹理完整，端部有钉孔。'],
  ['m12', '木-005', '胶合板托盘料', 'wood', ['1200×1000×14'], 88, '张', 'D3 周转区', '已拆托盘，尺寸统一。'],
  ['m13', '木-006', '实木地板坯料', 'wood', ['910×125×18'], 64, '箱', 'D3 周转区', '拆装地板，榫口基本完整。'],
  ['m14', '木-007', '竹胶模板', 'wood', ['1830×915×15'], 19, '张', 'D1 木料棚', '高周转模板，表面有局部划痕。'],

  ['m15', '砼-001', '预制混凝土叠合板', 'concrete', ['2400×1200×80'], 24, '块', 'E1 构件区', '同批次拆板，吊点完整。'],
  ['m16', '砼-002', '混凝土路缘石', 'concrete', ['600×600×50'], 132, '块', 'E3 铺装区', '表面轻微磨损，可用于园区道路。'],
  ['m17', '砼-003', '钢筋混凝土梁', 'concrete', ['300×450×3000'], 7, '根', 'E1 构件区', '切割段，需复核裂缝宽度。'],
  ['m18', '砼-004', '混凝土空心砌块', 'concrete', ['390×190×190'], 340, '块', 'E2 砌块区', '拆除后清理，缺角率低于 3%。'],
  ['m19', '砼-005', '预制楼梯段', 'concrete', ['1200×2800×180'], 4, '段', 'E1 构件区', '整段回收，踏步边缘完整。'],
  ['m20', '砼-006', '混凝土排水管', 'concrete', ['Ø600×2000'], 11, '节', 'E3 铺装区', '接口完好，内壁有沉积物。'],
  ['m21', '砼-007', '再生混凝土砖', 'concrete', ['240×115×53'], 420, '块', 'E2 砌块区', '再生骨料压制，颜色批次略有差异。'],

  ['m22', '玻-001', '中空玻璃单元', 'glass', ['1000×2000×6'], 6, '樘', 'F1 玻璃架', '单片规格较少，边框已拆除。'],
  ['m23', '玻-002', '钢化玻璃板', 'glass', ['1200×2400×8'], 17, '张', 'F1 玻璃架', '幕墙拆板，无自爆裂纹。'],
  ['m24', '玻-003', '夹胶玻璃', 'glass', ['1800×2400×10'], 8, '张', 'F2 立放区', '边缘有夹胶黄变，结构完整。'],
  ['m25', '玻-004', '防火玻璃', 'glass', ['1200×2400×12'], 5, '张', 'F2 立放区', '标识可辨，需整张吊运。'],
  ['m26', '玻-005', '玻璃幕墙板块', 'glass', ['1500×3000×10'], 13, '块', 'F1 玻璃架', '单元板块，附框已完整拆除。'],
  ['m27', '玻-006', '磨砂玻璃', 'glass', ['1000×2000×5'], 23, '张', 'F2 立放区', '室内隔断拆板，尺寸统一。'],
  ['m28', '玻-007', 'Low-E 玻璃', 'glass', ['1200×2000×6'], 10, '张', 'F1 玻璃架', '镀膜面有轻微划痕，需避光存放。'],

  ['m29', '塑-001', 'PVC 建筑模板', 'plastic', ['1200×2400×15'], 27, '张', 'G1 塑料区', '轻质高周转，表面附着少量砂浆。'],
  ['m30', '塑-002', '聚碳酸酯板', 'plastic', ['1000×2000×3'], 44, '张', 'G1 塑料区', '透明板材，局部有安装孔。'],
  ['m31', '塑-003', 'HDPE 板材', 'plastic', ['800×600×5'], 62, '张', 'G2 原料区', '耐化学板材，颜色为原色。'],
  ['m32', '塑-004', 'PVC 排水管', 'plastic', ['Ø110×3000'], 96, '根', 'G2 原料区', '管口切割平整，按根供应。'],
  ['m33', '塑-005', '塑料托盘料', 'plastic', ['1200×1000×150'], 35, '个', 'G3 周转区', '九脚托盘，承重标识清晰。'],
  ['m34', '塑-006', '亚克力板', 'plastic', ['1000×2000×4'], 18, '张', 'G1 塑料区', '展示道具拆板，表面有细纹。'],
  ['m35', '塑-007', '塑木地板', 'plastic', ['140×25×3000'], 118, '根', 'G3 周转区', '户外地板拆料，卡扣完整。'],

  ['m36', '砖-001', '烧结红砖', 'brick', ['240×115×53'], 560, '块', 'H1 砖垛', '拆墙回收，砂浆已清理。'],
  ['m37', '砖-002', '再生混凝土砖', 'brick', ['200×100×40'], 280, '块', 'H1 砖垛', '透水铺装砖，个别有缺角。'],
  ['m38', '砖-003', '陶土空心砖', 'brick', ['390×190×190'], 96, '块', 'H2 砌块区', '孔洞完整，适合非承重隔墙。'],
  ['m39', '砖-004', '耐火砖', 'brick', ['230×114×65'], 73, '块', 'H2 砌块区', '工业炉拆砖，需逐块检查裂纹。'],
  ['m40', '砖-005', '灰砂砖', 'brick', ['240×115×53'], 610, '块', 'H1 砖垛', '颜色均匀，边角完整。'],
  ['m41', '砖-006', '路沿砖', 'brick', ['500×250×80'], 58, '块', 'H3 室外区', '市政拆料，表面有轮胎印。'],
  ['m42', '砖-007', '旧青砖', 'brick', ['240×120×50'], 145, '块', 'H3 室外区', '传统青砖，可用于景观铺装。'],
];

await rm(materialsDir, { recursive: true, force: true });
await rm(revisionsDir, { recursive: true, force: true });
await mkdir(materialsDir, { recursive: true });
await mkdir(revisionsDir, { recursive: true });
await mkdir(generatedDir, { recursive: true });

const storageNotes = [
  '资料更新时间',
  '库存为现场盘点快照，出库前请再次复核。',
  '本条目含多个可用规格，请以选中的规格为准。',
];

const materials = definitions.map((definition, index) => {
  const [id, code, name, material, specs, stock, unit, location, description] = definition;
  const primaryImageKey = imageKeys[material];
  const secondaryImageKey = imageOrder[(index + 2) % imageOrder.length];
  const images = [
    imageUrl(primaryImageKey),
    imageUrl(secondaryImageKey, secondaryImageKey),
  ];
  const dimensions = specs[0];
  const condition = stock >= 100 ? 'B 级 · 批量可用' : stock >= 20 ? 'A2 级 · 状态良好' : 'A1 级 · 精选存量';
  const updatedDay = String(6 + (index % 5)).padStart(2, '0');

  return {
    id,
    code,
    name,
    material,
    materialLabel: categories[material],
    specs,
    primarySpec: specs[0],
    dimensions,
    stock,
    unit,
    location,
    condition,
    image: images[0],
    images,
    description,
    specRows: [
      { label: '主体规格', value: specs.join(' / ') },
      { label: '单件尺寸', value: dimensions },
      { label: '外观等级', value: condition },
      { label: '存放位置', value: location },
    ],
    batch: `RE-${String(2600 + index).padStart(5, '0')}`,
    inspectedAt: `2026-12-${updatedDay}`,
    updatedAt: `2026-12-${updatedDay}T08:20:00+08:00`,
    stockNote: storageNotes[index % storageNotes.length],
    seller: '循环建材现场仓',
  };
});

const catalog = [];
const revisions = {};
const revisionFiles = {};

for (const material of materials) {
  const canonical = { ...material, revision: '' };
  const revision = createHash('sha1').update(JSON.stringify(canonical)).digest('hex').slice(0, 16);
  const detail = { ...material, revision };
  const detailBytes = `${JSON.stringify(detail, null, 2)}\n`;
  await writeFile(join(materialsDir, `${material.id}.json`), detailBytes, 'utf8');
  await writeFile(
    join(revisionsDir, `${material.id}.json`),
    `${JSON.stringify({ id: material.id, revision })}\n`,
    'utf8',
  );

  const summary = {
    id: material.id,
    code: material.code,
    name: material.name,
    material: material.material,
    materialLabel: material.materialLabel,
    specs: material.specs,
    primarySpec: material.primarySpec,
    dimensions: material.dimensions,
    stock: material.stock,
    unit: material.unit,
    location: material.location,
    condition: material.condition,
    image: material.image,
    images: material.images,
    inspectedAt: material.inspectedAt,
    revision,
  };
  catalog.push(summary);
  revisions[material.id] = revision;
  revisionFiles[material.id] = revision;
}

const materialOptions = [
  { value: 'all', label: '全部材质', count: catalog.length },
  ...categoryOrder.map((value) => ({
    value,
    label: categories[value],
    count: catalog.filter((item) => item.material === value).length,
  })),
];

const specSeen = new Set();
const specOptions = [{ value: 'all', label: '全部规格', count: catalog.length }];
for (const item of catalog) {
  for (const spec of item.specs) {
    if (specSeen.has(spec)) continue;
    specSeen.add(spec);
    specOptions.push({
      value: spec,
      label: spec,
      count: catalog.filter((candidate) => candidate.specs.includes(spec)).length,
    });
  }
}

const version = {
  generatedAt: new Date().toISOString(),
  materials: revisionFiles,
};

await writeFile(join(publicDir, 'data', 'version.json'), `${JSON.stringify(version)}\n`, 'utf8');
await writeFile(
  join(generatedDir, 'catalog.ts'),
  [
    "import type { FilterOption, MaterialSummary } from '../types';",
    '',
    `export const catalog: MaterialSummary[] = ${JSON.stringify(catalog, null, 2)};`,
    '',
    `export const catalogRevisions: Record<string, string> = ${JSON.stringify(revisions, null, 2)};`,
    '',
    `export const materialOptions: FilterOption[] = ${JSON.stringify(materialOptions, null, 2)};`,
    '',
    `export const specOptions: FilterOption[] = ${JSON.stringify(specOptions, null, 2)};`,
    '',
  ].join('\n'),
  'utf8',
);

console.log(`Generated ${catalog.length} materials and ${specOptions.length - 1} spec filters.`);
