// 园林项目数据集生成器（固定种子，可重复执行）。
// 产出基准规模 base 与三倍规模 triple 两组数据：
//   public/data/<scale>/project.json        项目清单 + 苗木清单 + 分区块摘要
//   public/data/<scale>/zones/<zoneId>.json 分区注记与构件条目明细
//   public/icons/*.svg                      构件图标（另有 2 个被引用但不生成的缺失图标）
// 形态覆盖：无注记分区、单条注记分区、单分区数百条注记、图标引用缺失、
// 多字节中文与超长规格串；triple 的分区数/注记数/构件数/清单条数均为 base 的 3 倍。
import { mkdirSync, writeFileSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolveDirname();
function resolveDirname() {
  return dirname(fileURLToPath(import.meta.url));
}
const projectRoot = join(root, "..");
const dataRoot = join(projectRoot, "public", "data");
const iconRoot = join(projectRoot, "public", "icons");

function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const LONG_SPEC_DENSE =
  "苗木规格：胸径12-15cm（误差≤0.5cm），树高450-520cm，冠幅300-350cm，分枝点高度220cm，" +
  "土球直径不小于胸径8倍且完整不散，草绳+无纺布双层包扎，主枝保留3-5个匀称骨架枝，" +
  "移栽前72小时断根缩坨并喷施抗蒸腾剂，定植穴尺寸120cm×120cm×90cm，底部铺20cm碎石排水层，" +
  "回填改良种植土（泥炭:园土:腐熟松鳞=2:5:3），支撑采用四脚杉木杆并加橡胶垫防勒，" +
  "浇透定根水三遍，养护期24个月，成活率≥98%，死亡植株同规格同批次无偿补植";

const LONG_SPEC_COURT =
  "廊架木作规格：主材为印尼菠萝格防腐木，立柱截面180mm×180mm、长度3600mm，" +
  "横梁截面120mm×240mm、单根长度4200mm，格栅条45mm×90mm、中距120mm，" +
  "全部构件经真空加压CCA防腐处理（载药量≥6kg/m³）并涂刷两道户外木油，" +
  "金属连接件采用304不锈钢，基础为C25混凝土独立基础800mm×800mm×900mm，" +
  "顶面预留LED灯带线槽与检修口，整体抗风等级12级，竣工后提供十年防腐质保";

const LONG_LIST_SPEC =
  "特选苗：冠幅150-180cm，高度120-150cm，球形密实不偏冠，当年生新梢≥30cm，" +
  "容器苗或带完整土球，土球直径40cm，无病虫害与机械损伤，检疫证齐全，" +
  "到场后24小时内栽植，栽植密度36株/100㎡，养护期12个月，成活率≥95%";

// 图标目录：id -> [文件名, 中文标签, 主色, 图形种类]
const ICON_CATALOG = [
  ["ico-arbor-camphor", "香樟", "#2f7d4f", "tree"],
  ["ico-arbor-ginkgo", "银杏", "#c99a1e", "tree-gold"],
  ["ico-arbor-osmanthus", "桂花", "#7a9b3d", "tree"],
  ["ico-arbor-cherry", "染井吉野樱", "#d97a9b", "tree-pink"],
  ["ico-arbor-celtis", "朴树", "#3f8f5f", "tree"],
  ["ico-arbor-pine", "雪松", "#1f5c46", "pine"],
  ["ico-shrub-redrobin", "红叶石楠球", "#b03a2e", "shrub-red"],
  ["ico-shrub-ligustrum", "金叶女贞球", "#c7a81f", "shrub-gold"],
  ["ico-shrub-nandina", "南天竹", "#9c3b2e", "shrub"],
  ["ico-shrub-hydrangea", "绣球", "#3f6fb0", "shrub-blue"],
  ["ico-ground-ophiopogon", "麦冬", "#4a8c3f", "grass"],
  ["ico-ground-lawn", "高羊茅草坪", "#6aa84f", "lawn"],
  ["ico-ground-iris", "鸢尾", "#6a4c93", "flower-purple"],
  ["ico-flower-coreopsis", "金鸡菊", "#e0a312", "flower-gold"],
  ["ico-feature-stone", "景观置石", "#7d8288", "stone"],
  ["ico-pavilion", "防腐木廊架", "#8a5a33", "pavilion"],
  ["ico-water", "水体", "#2f7d99", "water"],
  ["ico-sun", "日照测点", "#d99a2b", "sun"],
  ["ico-elevation", "地形标高", "#8a7a55", "contour"]
];

// 被数据引用但故意不生成的图标（模拟构件图标资源缺失）
const MISSING_ICONS = [
  ["ico-aquatic-rare-fern", "水韭（稀有水生蕨类）"],
  ["ico-aquatic-iris", "黄菖蒲（水生）"]
];

function svgIcon([id, label, color, kind]) {
  const shapes = {
    tree: `<circle cx="16" cy="12" r="8" fill="${color}"/><circle cx="11" cy="15" r="5" fill="${color}" opacity="0.85"/><rect x="14.6" y="17" width="2.8" height="10" rx="1.2" fill="#7a5230"/>`,
    "tree-gold": `<circle cx="16" cy="12" r="8.5" fill="${color}"/><path d="M16 5l2.2 4.6 5 .7-3.6 3.5.9 5-4.5-2.4-4.5 2.4.9-5L8.8 10.3l5-.7z" fill="#f3d98b"/><rect x="14.7" y="18" width="2.6" height="9" rx="1.2" fill="#7a5230"/>`,
    "tree-pink": `<circle cx="16" cy="12" r="8" fill="${color}"/><circle cx="12" cy="10" r="3.4" fill="#f6c6d6"/><circle cx="20" cy="11" r="3.2" fill="#f6c6d6"/><circle cx="16" cy="8" r="3" fill="#fbe3ec"/><rect x="14.6" y="18" width="2.8" height="9" rx="1.2" fill="#7a5230"/>`,
    pine: `<path d="M16 4l6 9h-3.5l4.5 7H9l4.5-7H10z" fill="${color}"/><rect x="14.7" y="20" width="2.6" height="7" rx="1" fill="#6b4423"/>`,
    "shrub-red": `<ellipse cx="16" cy="18" rx="11" ry="8" fill="${color}"/><circle cx="11" cy="15" r="4" fill="#d96a5c"/><circle cx="20" cy="14" r="4.4" fill="#8e2f24"/><circle cx="16" cy="12" r="3.6" fill="#c44b3c"/>`,
    "shrub-gold": `<ellipse cx="16" cy="18" rx="11" ry="8" fill="${color}"/><circle cx="11" cy="15" r="4" fill="#e6cf5e"/><circle cx="20" cy="14" r="4.4" fill="#a8891a"/><circle cx="16" cy="12" r="3.6" fill="#d8bd35"/>`,
    shrub: `<ellipse cx="16" cy="18" rx="11" ry="8" fill="${color}"/><circle cx="12" cy="14" r="3" fill="#c96a4f"/><circle cx="19" cy="15" r="3" fill="#5d8f3c"/><circle cx="16" cy="11" r="2.6" fill="#b03a2e"/>`,
    "shrub-blue": `<ellipse cx="16" cy="19" rx="11" ry="7.5" fill="#4a77b8"/><circle cx="11" cy="15" r="3.2" fill="#9fc0e8"/><circle cx="17" cy="13.5" r="3.4" fill="#cfe0f6"/><circle cx="21" cy="16" r="2.8" fill="#7fa6d6"/>`,
    grass: `<path d="M6 27c1-8 2-13 5-19M13 27c0-9 1-15 3-21M20 27c1-8 2-13 5-18M10 27c-1-6-2-10-4-14M24 27c0-5 1-9 3-13" stroke="${color}" stroke-width="2.2" stroke-linecap="round" fill="none"/>`,
    lawn: `<rect x="4" y="18" width="24" height="9" rx="3" fill="${color}"/><path d="M8 18c0-4 1-7 3-9M14 18c0-5 1-9 3-11M20 18c0-4 1-7 3-9M25 18c0-3 1-5 2-7" stroke="#3f7a2e" stroke-width="1.8" stroke-linecap="round" fill="none"/>`,
    "flower-purple": `<path d="M16 27V15" stroke="#4a8c3f" stroke-width="2"/><circle cx="16" cy="11" r="3" fill="${color}"/><ellipse cx="11.5" cy="12" rx="3.4" ry="2.4" fill="#8d72c4"/><ellipse cx="20.5" cy="12" rx="3.4" ry="2.4" fill="#8d72c4"/><ellipse cx="16" cy="7.5" rx="2.4" ry="3.4" fill="#a48bd6"/><circle cx="16" cy="11" r="1.6" fill="#f3d98b"/>`,
    "flower-gold": `<path d="M16 27V15" stroke="#4a8c3f" stroke-width="2"/><g fill="${color}"><circle cx="16" cy="8" r="3"/><circle cx="11.5" cy="11" r="3"/><circle cx="20.5" cy="11" r="3"/><circle cx="13" cy="15.5" r="3"/><circle cx="19" cy="15.5" r="3"/></g><circle cx="16" cy="12" r="2.2" fill="#7a5230"/>`,
    stone: `<path d="M7 22l3-9 6-4 7 3 3 10z" fill="${color}"/><path d="M10 13l6-4 3 4-5 3z" fill="#9aa0a6"/><path d="M7 22h19" stroke="#5f6368" stroke-width="1.6"/>`,
    pavilion: `<path d="M5 11L16 5l11 6z" fill="${color}"/><rect x="7" y="11" width="18" height="2.4" fill="#6b4423"/><rect x="9" y="13.4" width="2.4" height="12" fill="${color}"/><rect x="20.6" y="13.4" width="2.4" height="12" fill="${color}"/><rect x="6" y="25" width="20" height="2.4" rx="1" fill="#6b4423"/>`,
    water: `<path d="M4 12c3-3 6-3 9 0s6 3 9 0 4-2 6-1M4 19c3-3 6-3 9 0s6 3 9 0 4-2 6-1M4 25c3-3 6-3 9 0s6 3 9 0 4-2 6-1" stroke="${color}" stroke-width="2.4" fill="none" stroke-linecap="round"/>`,
    sun: `<circle cx="16" cy="16" r="6" fill="${color}"/><g stroke="${color}" stroke-width="2.4" stroke-linecap="round"><path d="M16 3v4M16 25v4M3 16h4M25 16h4M7 7l2.8 2.8M22.2 22.2L25 25M25 7l-2.8 2.8M9.8 22.2L7 25"/></g>`,
    contour: `<path d="M4 22c4-8 8-10 12-10s8 2 12 10" stroke="${color}" stroke-width="2.2" fill="none"/><path d="M7 25c3-6 6-7 9-7s6 1 9 7" stroke="${color}" stroke-width="1.8" fill="none" opacity="0.7"/><path d="M9 18c2-4 4-5 7-5s5 1 7 5" stroke="${color}" stroke-width="1.6" fill="none" opacity="0.5"/>`
  };
  return `<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32" role="img" aria-label="${label}">${shapes[kind] ?? shapes.stone}</svg>\n`;
}

function writeIcons() {
  mkdirSync(iconRoot, { recursive: true });
  for (const icon of ICON_CATALOG) {
    writeFileSync(join(iconRoot, `${icon[0]}.svg`), svgIcon(icon), "utf8");
  }
  // 注意：MISSING_ICONS 中的图标刻意不写入磁盘，供 404 失败标识验收。
}

const SPECIES = [
  ["香樟", "Cinnamomum camphora", "乔木", "胸径15-18cm，树高550-650cm，冠幅350-400cm，分枝点220cm，带冠移植"],
  ["银杏", "Ginkgo biloba", "乔木", "胸径12-14cm，树高600-700cm，冠幅300cm，实生苗，秋季黄叶"],
  ["桂花", "Osmanthus fragrans", "乔木", "地径8-10cm，树高250-300cm，冠幅200cm，金桂品种，秋花浓香"],
  ["染井吉野樱", "Prunus × yedoensis", "乔木", "胸径10-12cm，树高400cm，冠幅280cm，嫁接口愈合良好"],
  ["朴树", "Celtis sinensis", "乔木", "胸径18-22cm，树高700cm，冠幅450cm，全冠熟货"],
  ["雪松", "Cedrus deodara", "乔木", "树高500-600cm，冠幅250cm，塔形端正，低位分枝"],
  ["红叶石楠球", "Photinia × fraseri", "灌木", "冠幅120-150cm，高度100-120cm，修剪球形，红叶期≥8个月"],
  ["金叶女贞球", "Ligustrum × vicaryi", "灌木", "冠幅80-100cm，高度70-90cm，金叶，修剪整齐"],
  ["南天竹", "Nandina domestica", "灌木", "高度60-90cm，3分枝以上，冬季红叶带果"],
  ["绣球", "Hydrangea macrophylla", "灌木", "高度40-60cm，冠幅50cm，蓝色花球，耐半阴"],
  ["麦冬", "Ophiopogon japonicus", "地被", "丛高15-25cm，每丛≥5芽，密度64丛/㎡，常绿"],
  ["高羊茅", "Festuca arundinacea", "地被", "草皮卷，纯度≥95%，覆土平整，成坪覆盖率≥98%"],
  ["鸢尾", "Iris tectorum", "地被", "高度30-40cm，3芽/丛，密度36丛/㎡，春末蓝紫花"],
  ["金鸡菊", "Coreopsis basalis", "地被", "高度25-35cm，盆栽苗，盛花期，密度49株/㎡"],
  ["八宝景天", "Sedum spectabile", "地被", "高度30-40cm，肉质叶，秋季粉红花序"],
  ["黄菖蒲", "Iris pseudacorus", "地被", "水生，株高60-90cm，3芽/丛，种植水深5-20cm"],
  ["再力花", "Thalia dealbata", "地被", "水生，株高120-160cm，盆栽定植，叶片完整"],
  ["睡莲", "Nymphaea tetragona", "水生", "根茎健壮带芽点，种植水深30-60cm，花色混色"],
  ["景观置石", "Granite rock", "构筑物", "天然花岗岩景石，单块重量800-1500kg，表面自然面"],
  ["防腐木廊架", "Pine wood pergola", "构筑物", "菠萝格防腐木，立柱180×180mm，含304不锈钢连接件"],
  ["透水铺装", "Permeable paving", "构筑物", "60mm透水砖+20mm中砂+150mm级配碎石，渗透系数≥1e-3m/s"],
  ["挡土墙", "Retaining wall", "构筑物", "C30混凝土挡墙，墙高1.2-2.4m，设泄水孔@2000mm"]
];

function buildNurseryList(scaleFactor, rng) {
  const items = [];
  const total = 48 * scaleFactor;
  for (let i = 0; i < total; i += 1) {
    const base = SPECIES[i % SPECIES.length];
    const batch = Math.floor(i / SPECIES.length);
    const isLong = i % 17 === 6;
    const quantity = base[2] === "构筑物"
      ? 1 + Math.floor(rng() * 6)
      : base[2] === "乔木"
        ? 12 + Math.floor(rng() * 80)
        : 120 + Math.floor(rng() * 900);
    items.push({
      id: `NL-${String(i + 1).padStart(4, "0")}`,
      code: `ML-${String(i + 1).padStart(3, "0")}`,
      name: base[0] + (scaleFactor > 1 && batch > 0 ? `（第${batch + 1}批次）` : ""),
      latin: base[1],
      category: base[2],
      spec: isLong ? LONG_LIST_SPEC : base[3] + (batch > 0 ? `；批次${batch + 1}，同规格复检合格` : ""),
      unit: base[2] === "构筑物" ? (base[0] === "景观置石" ? "块" : base[0] === "防腐木廊架" ? "座" : "m²") : base[2] === "乔木" ? "株" : base[0] === "高羊茅" ? "m²" : "丛",
      quantity,
      unitPrice: Math.round((8 + rng() * 480) * 100) / 100,
      batch: batch + 1
    });
  }
  return items;
}

const ARCHETYPES = [
  {
    code: "Z01", name: "入口形象区", archetype: "entrance", kind: "入口展示",
    color: "#3f7a52", fill: "#e9f2e6", notes: 6, components: 4, first: true
  },
  {
    code: "Z02", name: "中央草坪区", archetype: "lawn", kind: "开阔草坪",
    color: "#5d8f3c", fill: "#e7f4d9", notes: 0, components: 2
  },
  {
    code: "Z03", name: "园路花境区", archetype: "path", kind: "线性花境",
    color: "#b07d2f", fill: "#f7eedd", notes: 1, components: 3
  },
  {
    code: "Z04", name: "密林背景区", archetype: "dense", kind: "密林种植",
    color: "#2f6b4f", fill: "#dcebe0", notes: 320, components: 24, dense: true
  },
  {
    code: "Z05", name: "台地标高区", archetype: "terrace", kind: "地形台地",
    color: "#8a7a55", fill: "#ede8dc", notes: 24, components: 6
  },
  {
    code: "Z06", name: "日照条件区", archetype: "sunlight", kind: "日照分析",
    color: "#d99a2b", fill: "#fdf3d7", notes: 18, components: 5
  },
  {
    code: "Z07", name: "滨水湿地区", archetype: "water", kind: "滨水湿地",
    color: "#2f7d99", fill: "#dceef5", notes: 40, components: 8, missingIcons: true
  },
  {
    code: "Z08", name: "庭院休憩区", archetype: "court", kind: "庭院休憩",
    color: "#7a4f8f", fill: "#f1e7f3", notes: 12, components: 6, longCourt: true
  }
];

const NOTE_POOL = {
  planting: [
    (z, i, sp) => `${z.name}植被配置：${sp}，按设计株行距放样，栽植前核对苗木标签与检疫证。`,
    (z, i, sp) => `种植放样编号 P-${z.code}-${String(i + 1).padStart(3, "0")}：${sp}；定位偏差≤5cm。`,
    (z, i, sp) => `植被配置复核：${sp}，层次为乔木-灌木-地被三层，郁闭度控制 0.6-0.7。`
  ],
  elevation: [
    (z, i) => `地形标高注记：该点现状高程 +${(38 + (i % 17) * 0.35).toFixed(2)}m，设计标高 +${(38.4 + (i % 13) * 0.32).toFixed(2)}m，填方压实系数≥0.93。`,
    (z, i) => `台地标高：挡墙顶 +${(41 + (i % 9) * 0.4).toFixed(2)}m，墙底 +${(39 + (i % 7) * 0.3).toFixed(2)}m，泄水孔间距 2.0m。`,
    (z, i) => `排水坡向东南，纵坡 ${(0.6 + (i % 5) * 0.4).toFixed(1)}%，雨水口标高 +${(36 + (i % 11) * 0.5).toFixed(2)}m。`
  ],
  sunlight: [
    (z, i) => `日照条件：春分日有效日照 ${(4.5 + (i % 8) * 0.5).toFixed(1)}h，夏至日 ${(6 + (i % 6) * 0.5).toFixed(1)}h，满足乔木定植≥5h。`,
    (z, i) => `日照分析测点 S-${z.code}-${String(i + 1).padStart(2, "0")}：14:00 遮阴率 ${20 + (i % 6) * 10}%，喜阳地被保持全光照。`,
    (z, i) => `冬季（1月）日照 ${(3 + (i % 5) * 0.6).toFixed(1)}h，落叶乔木遮阴后林下光照仍满足麦冬生长。`
  ],
  design: [
    (z, i) => `设计交底注记：${z.name}按图施工，所有规格以苗木清单与本注记为准，变更须经设计确认。`,
    (z, i) => `施工顺序：地形整理→排水与挡墙→乔木定点栽植→灌木与地被→支撑与养护交接。`
  ]
};

function makePolygon(cx, cy, hw, hh, rng) {
  const cut = 42 + Math.floor(rng() * 30);
  const j = () => Math.round((rng() - 0.5) * 26);
  const x0 = cx - hw, x1 = cx + hw, y0 = cy - hh, y1 = cy + hh;
  return [
    [x0 + cut + j(), y0 + j()],
    [x1 - cut + j(), y0 + j()],
    [x1 + j(), y0 + cut + j()],
    [x1 + j(), y1 - cut + j()],
    [x1 - cut + j(), y1 + j()],
    [x0 + cut + j(), y1 + j()],
    [x0 + j(), y1 - cut + j()],
    [x0 + j(), y0 + cut + j()]
  ].map(([x, y]) => ({ x, y }));
}

function insetPoint(poly, rng, grid) {
  const xs = poly.map((p) => p.x), ys = poly.map((p) => p.y);
  const minX = Math.min(...xs), maxX = Math.max(...xs);
  const minY = Math.min(...ys), maxY = Math.max(...ys);
  const pad = 46;
  if (grid) {
    const { cols, rows, index } = grid;
    const gc = index % cols, gr = Math.floor(index / cols);
    const gx = minX + pad + ((maxX - minX - pad * 2) * (gc + 0.5)) / cols;
    const gy = minY + pad + ((maxY - minY - pad * 2) * (gr + 0.5)) / rows;
    return { x: Math.round(gx + (rng() - 0.5) * 18), y: Math.round(gy + (rng() - 0.5) * 18) };
  }
  return {
    x: Math.round(minX + pad + rng() * (maxX - minX - pad * 2)),
    y: Math.round(minY + pad + rng() * (maxY - minY - pad * 2))
  };
}

const COMPONENT_PLAN = {
  entrance: [
    ["CP-Z01-01", "香樟", "乔木", "胸径15-18cm，冠幅3.5m，株距6.0m，树池1.5m×1.5m", 18, "株", "ico-arbor-camphor"],
    ["CP-Z01-02", "红叶石楠球", "灌木", "冠幅1.2-1.5m，高度1.0-1.2m", 26, "株", "ico-shrub-redrobin"],
    ["CP-Z01-03", "麦冬", "地被", "丛高15-25cm，64丛/㎡", 220, "㎡", "ico-ground-ophiopogon"],
    ["CP-Z01-04", "入口景观置石", "构筑物", "天然花岗岩，单块1.2t，刻园名", 2, "块", "ico-feature-stone"]
  ],
  lawn: [
    ["CP-Z02-01", "高羊茅草坪", "地被", "草皮卷铺设，覆盖率≥98%，修剪高度5cm", 1480, "㎡", "ico-ground-lawn"],
    ["CP-Z02-02", "缀花地被", "地被", "金鸡菊+八宝景天混播，花期5-10月", 320, "㎡", "ico-flower-coreopsis"]
  ],
  path: [
    ["CP-Z03-01", "金鸡菊", "地被", "高度25-35cm，49株/㎡", 180, "株", "ico-flower-coreopsis"],
    ["CP-Z03-02", "荷兰菊", "地被", "高度40-60cm，36株/㎡", 160, "株", "ico-ground-iris"],
    ["CP-Z03-03", "园路透水铺装", "构筑物", "60mm透水砖，渗透系数≥1e-3m/s", 260, "m²", "ico-pavilion"]
  ],
  dense: Array.from({ length: 24 }, (_, i) => {
    const species = SPECIES[i % 6];
    const iconMap = ["ico-arbor-camphor", "ico-arbor-ginkgo", "ico-arbor-osmanthus", "ico-arbor-celtis", "ico-arbor-pine", "ico-shrub-nandina"];
    return [
      `CP-Z04-${String(i + 1).padStart(2, "0")}`,
      species[0],
      species[2],
      species[3] + (i % 7 === 0 ? `；${LONG_SPEC_DENSE.slice(0, 120)}…` : ""),
      species[2] === "乔木" ? 24 + i * 3 : 300 + i * 40,
      species[2] === "乔木" ? "株" : species[2] === "灌木" ? "株" : "㎡",
      iconMap[i % iconMap.length]
    ];
  }),
  terrace: [
    ["CP-Z05-01", "C30混凝土挡土墙", "构筑物", "墙高1.2-2.4m，设泄水孔@2000mm", 186, "m", "ico-elevation"],
    ["CP-Z05-02", "台地台阶", "构筑物", "芝麻灰花岗岩踏面，踏面350mm踢面150mm", 42, "级", "ico-feature-stone"],
    ["CP-Z05-03", "排水盲沟", "构筑物", "DN150穿孔管+级配碎石，外包土工布，纵坡≥0.5%", 96, "m", "ico-water"],
    ["CP-Z05-04", "朴树", "乔木", "胸径18-22cm，全冠熟货", 6, "株", "ico-arbor-celtis"],
    ["CP-Z05-05", "南天竹", "灌木", "高度60-90cm，3分枝以上", 140, "株", "ico-shrub-nandina"],
    ["CP-Z05-06", "麦冬", "地被", "台地坡面密植，64丛/㎡", 260, "㎡", "ico-ground-ophiopogon"]
  ],
  sunlight: [
    ["CP-Z06-01", "日照观测桩", "构筑物", "不锈钢测点桩，编号S-Z06-01..05", 5, "个", "ico-sun"],
    ["CP-Z06-02", "银杏", "乔木", "胸径12-14cm，秋季黄叶", 14, "株", "ico-arbor-ginkgo"],
    ["CP-Z06-03", "绣球", "灌木", "耐半阴，蓝色花球", 220, "株", "ico-shrub-hydrangea"],
    ["CP-Z06-04", "金叶女贞球", "灌木", "冠幅80-100cm", 90, "株", "ico-shrub-ligustrum"],
    ["CP-Z06-05", "鸢尾", "地被", "3芽/丛，36丛/㎡", 180, "㎡", "ico-ground-iris"]
  ],
  water: [
    ["CP-Z07-01", "黄菖蒲", "地被", "水生，株高60-90cm，水深5-20cm", 260, "丛", "ico-ground-iris"],
    ["CP-Z07-02", "再力花", "地被", "水生，株高120-160cm", 180, "丛", "ico-ground-iris"],
    ["CP-Z07-03", "睡莲", "水生", "根茎健壮，水深30-60cm", 120, "株", "ico-water"],
    ["CP-Z07-04", "水韭（稀有水生蕨类）", "地被", "特有珍稀水生蕨类，需洁净浅水，引用图标 ico-aquatic-rare-fern", 36, "丛", "ico-aquatic-rare-fern"],
    ["CP-Z07-05", "黄菖蒲（水生专类）", "地被", "水生专类种植，规格同CP-Z07-01", 200, "丛", "ico-aquatic-iris"],
    ["CP-Z07-06", "亲水驳岸", "构筑物", "自然石驳岸+松木桩，岸线长140m", 140, "m", "ico-feature-stone"],
    ["CP-Z07-07", "水体净化区", "构筑物", "水生植物净化床，面积420㎡", 420, "㎡", "ico-water"],
    ["CP-Z07-08", "桂花", "乔木", "岸侧列植，地径8-10cm", 10, "株", "ico-arbor-osmanthus"]
  ],
  court: [
    ["CP-Z08-01", "防腐木廊架", "构筑物", LONG_SPEC_COURT, 1, "座", "ico-pavilion"],
    ["CP-Z08-02", "桂花", "乔木", "金桂，地径8-10cm，冠幅200cm", 8, "株", "ico-arbor-osmanthus"],
    ["CP-Z08-03", "绣球", "灌木", "蓝色花球，高度40-60cm", 120, "株", "ico-shrub-hydrangea"],
    ["CP-Z08-04", "景观置石坐凳", "构筑物", "花岗岩整石，长1800mm", 6, "块", "ico-feature-stone"],
    ["CP-Z08-05", "麦冬", "地被", "林下满植", 160, "㎡", "ico-ground-ophiopogon"],
    ["CP-Z08-06", "染井吉野樱", "乔木", "胸径10-12cm", 6, "株", "ico-arbor-cherry"]
  ]
};

function buildZone(arch, instanceIndex, scaleFactor, layout) {
  const rng = mulberry32(0x9e3779b9 ^ (arch.code.charCodeAt(2) * 7919) ^ (instanceIndex * 104729) ^ (scaleFactor * 15485863));
  const id = scaleFactor === 1
    ? `${arch.code}-${arch.archetype.toUpperCase()}`
    : `${arch.code}-T${scaleFactor}-${instanceIndex + 1}`;
  const name = scaleFactor === 1 ? arch.name : `${arch.name}（三倍组${instanceIndex + 1}）`;
  const { cx, cy } = layout;
  const hw = arch.archetype === "dense" ? 300 : 250 + Math.floor(rng() * 30);
  const hh = arch.archetype === "dense" ? 210 : 180 + Math.floor(rng() * 26);
  const polygon = makePolygon(cx, cy, hw, hh, rng);
  const xs = polygon.map((p) => p.x), ys = polygon.map((p) => p.y);
  const bbox = { minX: Math.min(...xs), minY: Math.min(...ys), maxX: Math.max(...xs), maxY: Math.max(...ys) };
  const center = { x: Math.round((bbox.minX + bbox.maxX) / 2), y: Math.round((bbox.minY + bbox.maxY) / 2) };

  const annotations = [];
  const noteCount = arch.notes;
  const grid = arch.dense ? { cols: 20, rows: 16, index: 0 } : null;
  for (let i = 0; i < noteCount; i += 1) {
    const point = insetPoint(polygon, rng, grid ? { ...grid, index: i } : null);
    let kind = "design";
    if (arch.archetype === "terrace") kind = "elevation";
    else if (arch.archetype === "sunlight") kind = "sunlight";
    else if (arch.archetype === "path" || arch.archetype === "water" || arch.archetype === "dense") kind = i % 4 === 0 ? "elevation" : i % 5 === 0 ? "sunlight" : "planting";
    else if (arch.archetype === "entrance") kind = ["planting", "elevation", "sunlight", "design"][i % 4];
    else if (arch.archetype === "court") kind = i % 3 === 0 ? "design" : "planting";
    else kind = "planting";
    const builders = NOTE_POOL[kind] ?? NOTE_POOL.design;
    const builder = builders[i % builders.length];
    const species = SPECIES[(i + arch.code.charCodeAt(2)) % SPECIES.length];
    let text = builder({ name, code: arch.code }, i, species[3]);
    if (arch.dense && i % 37 === 6) text = `${text} 【超长规格】${LONG_SPEC_DENSE}`;
    if (arch.longCourt && i === 5) text = `庭院廊架交底：${LONG_SPEC_COURT}`;
    if (arch.archetype === "entrance" && i === 1) text = `入口主景树超长规格交底：${LONG_LIST_SPEC}`;
    const annotation = {
      id: `${id}-A${String(i + 1).padStart(4, "0")}`,
      zoneId: id,
      kind,
      x: point.x,
      y: point.y,
      text
    };
    if ((arch.archetype === "entrance" && i === 0) || (arch.dense && i % 53 === 0) || (arch.missingIcons && i === 2)) {
      annotation.iconRef = arch.missingIcons && i === 2 ? "icons/ico-aquatic-rare-fern.svg" : `icons/${COMPONENT_PLAN[arch.archetype][i % COMPONENT_PLAN[arch.archetype].length][6]}.svg`;
    }
    annotations.push(annotation);
  }

  const components = COMPONENT_PLAN[arch.archetype].map((row, ci) => {
    const point = insetPoint(polygon, rng, null);
    return {
      id: `${id}-C${String(ci + 1).padStart(2, "0")}`,
      zoneId: id,
      name: row[1],
      category: row[2],
      spec: row[3],
      quantity: row[4],
      unit: row[5],
      iconRef: `icons/${row[6]}.svg`,
      x: point.x,
      y: point.y
    };
  });

  const iconRefs = [...new Set(components.map((c) => c.iconRef).concat(annotations.filter((a) => a.iconRef).map((a) => a.iconRef)))];
  const missingRefs = iconRefs.filter((ref) => MISSING_ICONS.some(([mid]) => ref.includes(mid)));
  const failure = missingRefs.length > 0
    ? { type: "icon-missing", refs: missingRefs, message: `分区 ${name} 有 ${missingRefs.length} 个构件图标引用资源未能取得（404），已显示失败标识与回退标记` }
    : null;

  const summary = {
    id,
    code: arch.code + (scaleFactor > 1 ? `-${instanceIndex + 1}` : ""),
    name,
    archetype: arch.archetype,
    kind: arch.kind,
    polygon,
    center,
    bbox,
    color: arch.color,
    fill: arch.fill,
    annotationCount: annotations.length,
    componentCount: components.length,
    iconRefs,
    failure
  };
  return { summary, shard: { schema: "garden-zone/v1", zone: summary, annotations, components } };
}

function generateScale(scaleFactor) {
  const scale = scaleFactor === 1 ? "base" : "triple";
  const scaleDir = join(dataRoot, scale);
  const zoneDir = join(scaleDir, "zones");
  rmSync(scaleDir, { recursive: true, force: true });
  mkdirSync(zoneDir, { recursive: true });

  const zoneCount = ARCHETYPES.length * scaleFactor;
  const cols = scaleFactor === 1 ? 4 : 6;
  const rows = Math.ceil(zoneCount / cols);
  const pitchX = 760;
  const pitchY = 640;
  const zones = [];
  const shards = [];
  let zi = 0;
  for (const arch of ARCHETYPES) {
    for (let inst = 0; inst < scaleFactor; inst += 1) {
      const col = zi % cols;
      const row = Math.floor(zi / cols);
      const layout = { cx: 180 + col * pitchX, cy: 170 + row * pitchY };
      const { summary, shard } = buildZone(arch, inst, scaleFactor, layout);
      zones.push(summary);
      shards.push(shard);
      writeFileSync(join(zoneDir, `${summary.id}.json`), JSON.stringify(shard, null, 1), "utf8");
      zi += 1;
    }
  }
  const maxX = Math.max(...zones.map((z) => z.bbox.maxX));
  const maxY = Math.max(...zones.map((z) => z.bbox.maxY));
  const nurseryList = buildNurseryList(scaleFactor, mulberry32(0x1234abcd ^ scaleFactor));
  const firstScreen = zones.find((z) => z.archetype === "entrance");
  const manifest = {
    schema: "garden-plan-data/v1",
    scale,
    scaleFactor,
    project: {
      projectId: "GARDEN-P-2026-014",
      projectName: "云栖麓谷社区公园种植设计",
      client: "云栖麓谷建设指挥部",
      stage: "种植施工图 · 苗圃现场交底版",
      unit: "m",
      generatedAt: "2026-12-11T00:00:00+08:00",
      world: { width: Math.round(maxX + 120), height: Math.round(maxY + 120) }
    },
    firstScreenZoneId: firstScreen.id,
    nurseryList,
    zones
  };
  writeFileSync(join(scaleDir, "project.json"), JSON.stringify(manifest, null, 1), "utf8");

  const totals = {
    scale,
    zones: zones.length,
    annotations: shards.reduce((n, s) => n + s.annotations.length, 0),
    components: shards.reduce((n, s) => n + s.components.length, 0),
    nurseryItems: nurseryList.length,
    zonesWithoutNotes: zones.filter((z) => z.annotationCount === 0).length,
    zonesSingleNote: zones.filter((z) => z.annotationCount === 1).length,
    zonesDense: zones.filter((z) => z.annotationCount >= 200).length,
    zonesWithMissingIcons: zones.filter((z) => Boolean(z.failure)).length,
    longTexts: shards.reduce((n, s) => n + s.annotations.filter((a) => a.text.length >= 120).length + s.components.filter((c) => c.spec.length >= 120).length, 0)
  };
  return { manifest, totals };
}

writeIcons();
const base = generateScale(1);
const triple = generateScale(3);
writeFileSync(
  join(dataRoot, "manifest.json"),
  JSON.stringify({ schema: "garden-dataset-manifest/v1", scales: { base: base.totals, triple: triple.totals }, icons: ICON_CATALOG.map((i) => i[0]), missingIconRefs: MISSING_ICONS.map((i) => `icons/${i[0]}.svg`) }, null, 1),
  "utf8"
);
console.log("[generate-data] icons:", ICON_CATALOG.length, "emitted;", MISSING_ICONS.length, "missing refs");
console.log("[generate-data] base  :", JSON.stringify(base.totals));
console.log("[generate-data] triple:", JSON.stringify(triple.totals));
if (base.totals.zones * 3 !== triple.totals.zones || base.totals.annotations * 3 !== triple.totals.annotations || base.totals.nurseryItems * 3 !== triple.totals.nurseryItems) {
  console.error("[generate-data] 三倍规模倍数校验失败");
  process.exit(1);
}
console.log("[generate-data] OK");
