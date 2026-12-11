export interface MapLabelDatum {
  id: string;
  text: string;
  kind: string;
  x: number;
  y: number;
  classes: string[];
  attrs: Record<string, string>;
}

export interface LabelSet {
  profile: 'sparse' | 'dense';
  width: number;
  height: number;
  count: number;
  labels: MapLabelDatum[];
}

interface KindConfig {
  kind: string;
  cls: string;
  weight: number;
  texts: string[];
  majorRate?: number;
}

export const MAP_WIDTH = 1280;
export const MAP_HEIGHT = 720;

export const LABEL_KINDS: KindConfig[] = [
  { kind: 'elevation', cls: 'label-elevation', weight: 0.17, texts: ['3892', '4126', '3570', '4018', '3764', '4251', '3688', '3957', '4302', '3490'], majorRate: 0.18 },
  { kind: 'peak', cls: 'label-peak', weight: 0.08, texts: ['鹰嘴峰', '北岱峰', '雪宝顶', '黑石峰', '望乡台', '铁刃峰', '苍岭尖', '云脊峰'] },
  { kind: 'village', cls: 'label-village', weight: 0.1, texts: ['石板村', '河口屯', '松木寨', '清泉村', '垭口村', '北坡营地', '西林村', '高家堡'], majorRate: 0.2 },
  { kind: 'river', cls: 'label-river', weight: 0.09, texts: ['青龙河', '白水江', '乱石溪', '红河支流', '冰斗河', '九曲溪'] },
  { kind: 'road', cls: 'label-road', weight: 0.08, texts: ['救援通道', '乡道 Y012', '盘山公路', '林道', '防火道'] },
  { kind: 'rescue', cls: 'label-rescue', weight: 0.06, texts: ['救援点 A', '救援点 B', '指挥站', '医疗点', '索道站'] },
  { kind: 'contour', cls: 'label-contour', weight: 0.12, texts: ['3200', '3400', '3600', '3800', '4000', '4200'] },
  { kind: 'spot', cls: 'label-spot', weight: 0.05, texts: ['高程点 3892', '三角点', '水准点', 'BM-07'] },
  { kind: 'lake', cls: 'label-lake', weight: 0.04, texts: ['天池', '镜湖', '冰蚀湖', '月牙湖'] },
  { kind: 'bridge', cls: 'label-bridge', weight: 0.03, texts: ['一号桥', '索道桥', '过水桥'] },
  { kind: 'pass', cls: 'label-pass', weight: 0.03, texts: ['石棉垭口', '北垭口', '风雪口'] },
  { kind: 'snow', cls: 'label-snow', weight: 0.03, texts: ['永久积雪', '粒雪盆', '雪线 4200'] },
  { kind: 'cliff', cls: 'label-cliff', weight: 0.04, texts: ['断崖', '鹰嘴崖', '陡崖带'] },
  { kind: 'forest', cls: 'label-forest', weight: 0.04, texts: ['针叶林', '混交林', '灌木林'] },
  { kind: 'glacier', cls: 'label-glacier', weight: 0.03, texts: ['一号冰川', '冰舌', '冰裂缝区'] },
  { kind: 'boundary', cls: 'label-boundary', weight: 0.01, texts: ['救援队责任区', '管制界线', '景区边界'] },
];

export function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function pickKind(rng: () => number): KindConfig {
  const total = LABEL_KINDS.reduce((sum, item) => sum + item.weight, 0);
  let roll = rng() * total;
  for (const kind of LABEL_KINDS) {
    roll -= kind.weight;
    if (roll <= 0) return kind;
  }
  return LABEL_KINDS[0];
}

function makeLabel(index: number, kind: KindConfig, x: number, y: number, rng: () => number): MapLabelDatum {
  const text = kind.texts[Math.floor(rng() * kind.texts.length)];
  const classes = ['map-label', kind.cls];
  if (kind.majorRate && rng() < kind.majorRate) classes.push('major');
  return {
    id: `L${String(index + 1).padStart(4, '0')}`,
    text,
    kind: kind.kind,
    x: Math.round(x),
    y: Math.round(y),
    classes,
    attrs: { 'data-kind': kind.kind },
  };
}

export function generateLabelSets(seed = 20261211): { sparse: LabelSet; dense: LabelSet } {
  const sparseRng = mulberry32(seed + 1);
  const sparseLabels: MapLabelDatum[] = [];
  LABEL_KINDS.forEach((kind, kindIndex) => {
    for (let repeat = 0; repeat < 2; repeat += 1) {
      const index = sparseLabels.length;
      const columns = 8;
      const col = kindIndex % columns;
      const row = Math.floor(kindIndex / columns) * 2 + repeat;
      const x = 70 + col * 150 + (sparseRng() - 0.5) * 40;
      const y = 60 + row * 150 + (sparseRng() - 0.5) * 30;
      sparseLabels.push(makeLabel(index, kind, Math.max(24, Math.min(MAP_WIDTH - 80, x)), Math.max(24, Math.min(MAP_HEIGHT - 40, y)), sparseRng));
    }
  });

  const denseRng = mulberry32(seed + 2);
  const clusterCenters = [
    { x: 320, y: 260 },
    { x: 760, y: 220 },
    { x: 560, y: 500 },
    { x: 1020, y: 470 },
  ];
  const denseLabels: MapLabelDatum[] = [];
  const DENSE_COUNT = 1200;
  for (let index = 0; index < DENSE_COUNT; index += 1) {
    const kind = pickKind(denseRng);
    let x: number;
    let y: number;
    if (denseRng() < 0.62) {
      const center = clusterCenters[Math.floor(denseRng() * clusterCenters.length)];
      x = center.x + (denseRng() - 0.5) * 300;
      y = center.y + (denseRng() - 0.5) * 220;
    } else {
      x = denseRng() * MAP_WIDTH;
      y = denseRng() * MAP_HEIGHT;
    }
    denseLabels.push(makeLabel(index, kind, x, y, denseRng));
  }
  return {
    sparse: { profile: 'sparse', width: MAP_WIDTH, height: MAP_HEIGHT, count: sparseLabels.length, labels: sparseLabels },
    dense: { profile: 'dense', width: MAP_WIDTH, height: MAP_HEIGHT, count: denseLabels.length, labels: denseLabels },
  };
}
