import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const generatedAt = '2026-12-11T00:00:00+08:00';
const seed = 20261211;

const instrumentLabels = {
  online: '仪器在线',
  degraded: '仪器降级',
  maintenance: '仪器维护中',
  offline: '仪器离线',
  unknown: '仪器状态未知',
};

const targets = [
  { name: 'M31 仙女座星系', ra: '00h42m44.33s', dec: '+41°16′07.5″', signal: '2.537', exponent: '6', status: 'online', station: '紫金山·盱眙站', note: 'M31 站：Hα 积分 1200 s，视向速度约 −300 km·s⁻¹；旋臂与尘埃带结构清晰。' },
  { name: 'M42 猎户座大星云', ra: '05h35m17.30s', dec: '−05°23′28.0″', signal: '4.82', exponent: '3', status: 'degraded', station: '国家天文台·兴隆站', note: '猎户座站：中心 Hα 亮区饱和约 0.8%，建议降低增益；导星指向 Trapezium 四边形。' },
  { name: 'M45 昴星团', ra: '03h47m24.00s', dec: '+24°07′00.0″', signal: '1.16', exponent: '4', status: 'online', station: '丽江·高美古站', note: '昴星团站：蓝色反射星云与 3σ 背景起伏一致，大气透明度 0.91。' },
  { name: 'M1 蟹状星云', ra: '05h34m31.94s', dec: '+22°00′52.2″', signal: '3.05', exponent: '−2', status: 'online', station: '上海·佘山站', note: '蟹状星云站：脉冲星计时残差小于 0.02 ms，同步辐射谱指数约 −2.0。' },
  { name: 'M51 涡状星系', ra: '13h29m52.70s', dec: '+47°11′43.0″', signal: '7.41', exponent: '5', status: 'maintenance', station: '新疆·南山站', note: '涡状星系站：旋臂 HII 区流量稳定，星系倾角约 22°，维护期间仅接收离线缓存。' },
  { name: 'M104 草帽星系', ra: '12h39m59.40s', dec: '−11°37′23.0″', signal: '6.20', exponent: '3', status: 'online', station: '云南·凤凰山站', note: '草帽星系站：尘埃带遮挡明显，红外与光学坐标偏差约 +0.4″。' },
  { name: 'NGC 7000 北美洲星云', ra: '20h58m48.00s', dec: '+44°20′00.0″', signal: '2.94', exponent: '4', status: 'degraded', station: '河北·怀来站', note: '北美洲星云站：电离氢区前缘温度约 8000 K，注意低仰角大气消光。' },
  { name: 'NGC 6960 面纱星云', ra: '20h45m58.00s', dec: '+30°42′30.0″', signal: '1.88', exponent: '3', status: 'online', station: '青海·德令哈站', note: '面纱星云站：纤维状激波结构完整，[O III] 5007 Å 通道增强。' },
  { name: 'IC 1396 象鼻管星云', ra: '21h36m00.00s', dec: '+57°30′00.0″', signal: '5.12', exponent: '5', status: 'unknown', station: '黑龙江·漠河站', note: '象鼻管星云站：暗云柱边缘密度梯度高于 10⁴ cm⁻³，仪器状态标记待值班确认。' },
  { name: "Barnard's Star 巴纳德星", ra: '17h57m48.50s', dec: '+04°41′36.0″', signal: '9.31', exponent: '−1', status: 'online', station: '山东·泰山站', note: '巴纳德星站：自行约 10.3 arcsec/yr，近红外流量稳定，适合作为位置基准。' },
  { name: 'T Tauri 金牛座T', ra: '04h21m59.40s', dec: '+19°32′07.0″', signal: '4.07', exponent: '2', status: 'offline', station: '北京·怀柔站', note: '金牛座 T 站：原行星盘 1.3 mm 余辉监测中，仪器离线前已保存本轮排程。' },
  { name: 'Sirius 天狼星', ra: '06h45m08.90s', dec: '−16°42′58.0″', signal: '1.02', exponent: '−4', status: 'online', station: '海南·三亚站', note: '天狼星站：主星饱和，伴星 B 定位误差 0.1″；不要把导星误判为目标。' },
  { name: 'Vega 织女一', ra: '18h36m56.30s', dec: '+38°47′01.0″', signal: '8.64', exponent: '3', status: 'online', station: '江苏·紫金山站', note: '织女星站：标准星通量校准完成，紫外端修正系数 1.08。' },
  { name: 'Betelgeuse 参宿四', ra: '05h55m10.30s', dec: '+07°24′25.0″', signal: '3.33', exponent: '2', status: 'degraded', station: '陕西·临潼站', note: '参宿四站：光度周期约 400 d，干涉半直径约 21 mas。' },
  { name: 'Rigel 参宿七', ra: '05h14m32.30s', dec: '−08°12′06.0″', signal: '7.77', exponent: '4', status: 'online', station: '四川·稻城站', note: '参宿七站：蓝超巨星风密度 log n ≈ 12.6，光谱线轮廓稳定。' },
  { name: 'PSR B0531+21 蟹状脉冲星', ra: '05h34m31.97s', dec: '+22°00′52.2″', signal: '6.55', exponent: '−3', status: 'online', station: '新疆·乌鲁木齐站', note: '蟹状脉冲星站：周期 33.1 ms，射电相位与 X 射线相位对齐。' },
  { name: 'NGC 6563 Hα 发射星云', ra: '17h52m47.00s', dec: '−25°54′00.0″', signal: '2.21', exponent: '5', status: 'maintenance', station: '云南·丽江站', note: 'NGC 6563 站：Hα 与 [N II] 6584 Å 狭缝谱已采集，上标波长标记保持原样。' },
  { name: 'NGC 4038/4039 “天线星系”', ra: '12h01m53.00s', dec: '−18°52′10.0″', signal: '4.46', exponent: '4', status: 'online', station: '广东·深圳站', note: '天线星系站：双核碰撞体 CO 线宽 Δv ≈ 220 km/s，潮汐尾坐标已复核。' },
];

const unifiedTemplate = [
  '<span class="obs-fragment obs-target-fragment" data-fragment-id="{{fragmentId}}" data-target-id="{{targetId}}">',
  '<strong class="obs-target-name">{{targetName}}</strong>',
  '<span class="obs-coordinates">坐标 RA {{ra}} · Dec {{dec}}</span>',
  '<span class="obs-science">科学信号 {{signal}}×10<sup>{{exponent}}</sup> 单位</span>',
  '<span class="obs-instrument">',
  '<span class="instrument-marker is-{{instrumentStatus}}" data-status="{{instrumentStatus}}">',
  '<span class="marker-dot" aria-hidden="true"></span>{{instrumentLabel}}</span>',
  '<span class="station-note obs-station-note">{{stationNote}}</span>',
  '</span></span>',
].join('');

const scheduleOrigin = {
  context: 'schedule',
  path: 'schedule-list > article.schedule-card > .chart-container > .chart-annotation-slot',
  order: 0,
};

const fragments = [];
const catalogEntries = [];

targets.forEach((target, index) => {
  const number = String(index + 1).padStart(3, '0');
  const fragmentId = `FR-OK-${number}`;
  const catalogId = `CAT-${number}`;
  const targetId = `OBS-${number}`;
  const values = {
    fragmentId,
    targetId,
    targetName: target.name,
    ra: target.ra,
    dec: target.dec,
    signal: target.signal,
    exponent: target.exponent,
    instrumentStatus: target.status,
    instrumentLabel: instrumentLabels[target.status],
    stationNote: target.note,
  };
  const expectedVisibleText =
    `${target.name}坐标 RA ${target.ra} · Dec ${target.dec}` +
    `科学信号 ${target.signal}×10${target.exponent} 单位` +
    `${instrumentLabels[target.status]}${target.note}`;

  fragments.push({
    id: fragmentId,
    kind: 'legal-reference',
    referenceKinds: ['target-name', 'coordinates', 'superscript'],
    station: target.station,
    origin: { ...scheduleOrigin, order: index },
    template: unifiedTemplate,
    values,
    expectedVisibleText,
    expectedDecision: 'public',
  });

  catalogEntries.push({
    id: catalogId,
    fragmentId,
    targetId,
    targetName: target.name,
    ra: target.ra,
    dec: target.dec,
    station: target.station,
    instrumentStatus: target.status,
    order: index,
  });
});

const legacyAttributeTemplate =
  '<span class="target-catalog-item" data-target-id="{{targetId}}" title="{{targetName}}">' +
  '<strong class="target-name-text">{{targetName}}</strong></span>';

const singleQuoteAttributeTemplate =
  "<span class=\"target-catalog-item\" data-target-id='{{targetId}}' title='{{targetName}}'>" +
  "<span class=\"target-name-text\">{{targetName}}</span></span>";

const instrumentEscapeTemplate = [
  '<span class="obs-fragment obs-target-fragment" data-fragment-id="{{fragmentId}}" data-target-id="{{targetId}}">',
  '<span class="obs-instrument">',
  '<span class="instrument-marker is-{{instrumentStatus}}" data-status="{{instrumentStatus}}">',
  '<span class="marker-dot" aria-hidden="true"></span>{{instrumentMarker}}</span>',
  '<span class="station-note obs-station-note">{{stationNote}}</span>',
  '</span></span>',
].join('');

const suspicious = [
  {
    id: 'FR-BAD-001',
    template: legacyAttributeTemplate,
    values: {
      targetId: 'BAD-001',
      targetName: 'NGC-224" onmouseover="window.__OBS_ATTACK_001__=true" data-probe="',
    },
    expectedCategories: ['attribute'],
  },
  {
    id: 'FR-BAD-002',
    template:
      '<span class="obs-fragment obs-target-fragment" data-fragment-id="FR-BAD-002" data-target-id="BAD-002">' +
      '<strong class="obs-target-name">{{targetName}}</strong></span>',
    values: {
      targetName: 'M42 猎户座 <img src="x" onerror="window.__OBS_ATTACK_002__=true">',
    },
    expectedCategories: ['element', 'attribute'],
  },
  {
    id: 'FR-BAD-003',
    template: singleQuoteAttributeTemplate,
    values: {
      targetId: 'BAD-003',
      targetName: "M45' onfocus='window.__OBS_ATTACK_003__=true",
    },
    expectedCategories: ['attribute'],
  },
  {
    id: 'FR-BAD-004',
    template: instrumentEscapeTemplate,
    values: {
      fragmentId: 'FR-BAD-004',
      targetId: 'BAD-004',
      instrumentStatus: 'online',
      instrumentMarker:
        '● ONLINE</span></span><div class="chart-escape"><p class="outside-text">嵌套仪器标记闭合后，说明试图跳出图表容器</p></div><span class="station-note">',
      stationNote: '这段自由说明必须保留在图表注释槽内。',
    },
    expectedCategories: ['element', 'attribute'],
  },
  {
    id: 'FR-BAD-005',
    template: instrumentEscapeTemplate,
    values: {
      fragmentId: 'FR-BAD-005',
      targetId: 'BAD-005',
      instrumentStatus: 'degraded',
      instrumentMarker: '● DEGRADED',
      stationNote:
        '校准备注含近似关闭串：</span > </div > </section ><p class="outside-chart">说明文字被推出图表容器</p>',
    },
    expectedCategories: ['element'],
  },
  {
    id: 'FR-BAD-006',
    template: legacyAttributeTemplate,
    values: {
      targetId: 'BAD-006',
      targetName: 'Vega"><svg/onload="window.__OBS_ATTACK_006__=true">',
    },
    expectedCategories: ['attribute', 'element'],
  },
];

for (const item of suspicious) {
  fragments.push({
    id: item.id,
    kind: 'suspicious',
    station: '未知提交站',
    origin: { ...scheduleOrigin, order: 100 + fragments.length },
    template: item.template,
    values: item.values,
    expectedDecision: 'return',
    expectedCategories: item.expectedCategories,
  });
}

const corpus = { generatedAt, seed, fragments, catalogEntries };

function expandForScale(source, factor = 3) {
  const expandedFragments = [];
  const expandedCatalogEntries = [];

  for (let copy = 0; copy < factor; copy += 1) {
    const suffix = copy === 0 ? '' : `-S${copy + 1}`;
    const fragmentIdMap = new Map();

    for (const fragment of source.fragments) {
      const expandedId = `${fragment.id}${suffix}`;
      fragmentIdMap.set(fragment.id, expandedId);
      const values = { ...fragment.values };
      if (Object.prototype.hasOwnProperty.call(values, 'fragmentId')) {
        values.fragmentId = expandedId;
      }
      expandedFragments.push({
        ...fragment,
        id: expandedId,
        values,
        origin: { ...fragment.origin, order: fragment.origin.order + copy * 10_000 },
      });
    }

    for (const entry of source.catalogEntries) {
      expandedCatalogEntries.push({
        ...entry,
        id: `${entry.id}${suffix}`,
        fragmentId: fragmentIdMap.get(entry.fragmentId) ?? entry.fragmentId,
        order: entry.order + copy * 1_000,
      });
    }
  }

  return { factor, generatedAt, seed, fragments: expandedFragments, catalogEntries: expandedCatalogEntries };
}

const scaleCorpus = expandForScale(corpus, 3);
const dataPath = join(root, 'data', 'observatory-corpus.json');
const scaleDataPath = join(root, 'data', 'corpus.scale.json');
const generatedDir = join(root, 'src', 'generated');
mkdirSync(generatedDir, { recursive: true });
writeFileSync(dataPath, `${JSON.stringify(corpus, null, 2)}\n`, 'utf8');
writeFileSync(scaleDataPath, `${JSON.stringify(scaleCorpus, null, 2)}\n`, 'utf8');

const generatedTs = `// AUTO-GENERATED by scripts/generate-corpus.mjs; do not edit by hand.\n` +
  `import type { CatalogEntry, FragmentRecord } from '../core/types.js';\n\n` +
  `export const generatedAt = ${JSON.stringify(generatedAt)};\n` +
  `export const corpusSeed = ${seed};\n\n` +
  `export const baseFragments: FragmentRecord[] = ${JSON.stringify(fragments, null, 2)};\n\n` +
  `export const catalogEntries: CatalogEntry[] = ${JSON.stringify(catalogEntries, null, 2)};\n`;
writeFileSync(join(generatedDir, 'corpus.ts'), generatedTs, 'utf8');

console.log(JSON.stringify({
  dataPath,
  scaleDataPath,
  generatedPath: join(generatedDir, 'corpus.ts'),
  fragments: fragments.length,
  legalFragments: targets.length,
  suspiciousFragments: suspicious.length,
  catalogEntries: catalogEntries.length,
  scaleFragments: scaleCorpus.fragments.length,
  scaleCatalogEntries: scaleCorpus.catalogEntries.length,
  bytes: Buffer.byteLength(generatedTs),
}, null, 2));
