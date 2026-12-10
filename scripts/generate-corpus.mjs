import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');

const BASE_EXHIBITS = [
  { title: '古城轴线·中轴记忆', theme: '古城轴线', summary: '以古城轴线为叙事线索，包含中轴记忆相关的高对比画面、可读标题与城市图层。', colors: ['#071a33', '#0e3b5c', '#67e8f9', '#f6c453'] },
  { title: '码头号子·江岸工业', theme: '江岸工业', summary: '以码头、吊机与号子声为线索，呈现江岸工业遗产的多层分辨率展陈画面。', colors: ['#101827', '#334155', '#38bdf8', '#fb923c'] },
  { title: '工业遗产·厂房再生', theme: '工业遗产', summary: '记录厂房结构、旧设备与再生展线，画布按当前档位只解码所需分辨率。', colors: ['#17130f', '#3f2d20', '#f59e0b', '#93c5fd'] },
  { title: '戏曲舞台·声场档案', theme: '戏曲舞台', summary: '以戏曲舞台、唱腔波形与档案字幕组成动效区和图表化信息区。', colors: ['#210b18', '#5b1a3a', '#fb7185', '#fde68a'] },
  { title: '非遗手艺·匠作传承', theme: '非遗手艺', summary: '展示手艺工序、工具图层与传承人口述摘要，弱网下仍保留可读文本块。', colors: ['#122018', '#1f4d3a', '#34d399', '#fbbf24'] },
  { title: '城市规划·未来沙盘', theme: '城市规划', summary: '用规划网格、指标曲线与未来沙盘图层表达城市更新节奏。', colors: ['#081426', '#1d4ed8', '#22d3ee', '#a78bfa'] },
  { title: '档案馆·口述历史', theme: '档案馆', summary: '以档案盒、时间线和口述历史标题构成可复核的展陈媒体样例。', colors: ['#1c1710', '#574327', '#eab308', '#d6d3d1'] },
  { title: '少年宫·美育课程', theme: '少年宫', summary: '用明亮色块、课程图表和互动动效呈现美育课程批次。', colors: ['#102033', '#0f766e', '#5eead4', '#f472b6'] },
  { title: '美术馆·展品导览', theme: '美术馆', summary: '以展厅墙面、展品编号和导览曲线组成多分辨率媒体与图表信息。', colors: ['#111827', '#374151', '#e5e7eb', '#60a5fa'] },
  { title: '音乐厅·现场声学', theme: '音乐厅', summary: '将现场声学数据映射为柱状图、波形动效和舞台灯光图层。', colors: ['#160f2e', '#4c1d95', '#a78bfa', '#22d3ee'] },
  { title: '图书馆·文献修复', theme: '图书馆', summary: '以书页纹理、修复流程和文献统计呈现安静而清晰的信息区。', colors: ['#1a140d', '#713f12', '#fcd34d', '#86efac'] },
  { title: '纪念广场·公共记忆', theme: '纪念广场', summary: '用广场轴线、人群光点和公共记忆时间轴验证长会话渲染保持。', colors: ['#0b1220', '#1e3a8a', '#93c5fd', '#f8fafc'] },
];

const CHART_LABELS = ['09', '10', '11', '12', '14', '15', '16', '17'];
const BATCH_ID = 'GSB-EXHIBIT-20261210';

function stableHash(value) {
  return createHash('sha256').update(JSON.stringify(value, Object.keys(value).sort())).digest('hex');
}

function buildProfile(profile, count) {
  const exhibits = Array.from({ length: count }, (_, index) => {
    const cycle = Math.floor(index / BASE_EXHIBITS.length);
    const baseIndex = index % BASE_EXHIBITS.length;
    const base = BASE_EXHIBITS[baseIndex];
    const variant = cycle === 0 ? '' : `·延展${cycle === 1 ? '一' : '二'}`;
    const ordinal = index + 1;
    const id = `exhibit-${String(ordinal).padStart(2, '0')}`;
    const wave = [126, 188, 246, 318, 264, 342, 398, 286];
    const values = CHART_LABELS.map((_, point) => {
      const drift = (ordinal * 13 + point * 17 + (profile === 'scale' ? 31 : 0)) % 41;
      return Math.max(42, wave[point] + drift - 20);
    });
    return {
      id,
      ordinal,
      title: `${base.title}${variant}`,
      theme: base.theme,
      summary: base.summary,
      batchId: BATCH_ID,
      palette: {
        skyTop: base.colors[0],
        skyBottom: base.colors[1],
        glow: base.colors[2],
        window: base.colors[3],
      },
      poster: `media/${profile}/${id}-960.jpg`,
      resolutions: [480, 960, 1440].map((width) => ({
        width,
        src: `media/${profile}/${id}-${width}.jpg`,
      })),
      chart: { labels: CHART_LABELS, values },
      animationLayers: profile === 'scale' ? 3 : 2,
      animationDensity: profile === 'scale' ? 3 : 1,
    };
  });
  const canonical = {
    schema: 'gsb-exhibition-corpus/v1',
    profile,
    batchId: BATCH_ID,
    mediaCount: count,
    contentDate: '2026-12-10',
    exhibits,
  };
  return {
    ...canonical,
    fingerprint: stableHash(canonical),
  };
}

const standard = buildProfile('standard', 12);
const scale = buildProfile('scale', 36);

const publicDataDir = resolve(root, 'public/data');
const srcDataDir = resolve(root, 'src/data');
mkdirSync(publicDataDir, { recursive: true });
mkdirSync(srcDataDir, { recursive: true });

writeFileSync(resolve(publicDataDir, 'media-corpus.json'), JSON.stringify({
  schema: 'gsb-exhibition-corpus/v1',
  batchId: BATCH_ID,
  standard,
  scale,
}, null, 2) + '\n');

const profileModule = (profile) => `// 由 scripts/generate-corpus.mjs 确定性生成，请勿手工修改。
import type { CorpusProfile } from '../types';

export const CORPUS_BATCH_ID = ${JSON.stringify(BATCH_ID)};

export const CORPUS: CorpusProfile = ${JSON.stringify(profile, null, 2)};

export const CORPUS_FINGERPRINT = ${JSON.stringify(profile.fingerprint)};
`;
writeFileSync(resolve(srcDataDir, 'corpus.standard.generated.ts'), profileModule(standard));
writeFileSync(resolve(srcDataDir, 'corpus.scale.generated.ts'), profileModule(scale));
writeFileSync(resolve(srcDataDir, 'corpus.generated.ts'), `export { CORPUS as STANDARD_CORPUS, CORPUS_FINGERPRINT as STANDARD_FINGERPRINT } from './corpus.standard.generated';
export { CORPUS as SCALE_CORPUS, CORPUS_FINGERPRINT as SCALE_FINGERPRINT } from './corpus.scale.generated';
`);

console.log(JSON.stringify({
  batchId: BATCH_ID,
  standardMediaCount: standard.mediaCount,
  standardFingerprint: standard.fingerprint,
  scaleMediaCount: scale.mediaCount,
  scaleFingerprint: scale.fingerprint,
}, null, 2));
