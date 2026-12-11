export type ArchiveScale = 1 | 3;

export type SampleStatus = "active" | "void" | "replaced";

export interface NurserySample {
  code: string;
  areaId: string;
  areaLabel: string;
  areaName: string;
  species: string;
  age: string;
  inspected: number;
  description: string;
  image?: string;
  status: SampleStatus;
  replaces?: string;
}

export interface AreaGroup {
  id: string;
  label: string;
  name: string;
  samples: NurserySample[];
}

export interface ArchiveData {
  areas: AreaGroup[];
  samples: NurserySample[];
  scale: ArchiveScale;
  sourceCount: number;
  duplicateCount: number;
  retiredCount: number;
}

interface AreaSeed {
  id: string;
  label: string;
  name: string;
  count: number;
  terrain: string;
}

const AREA_SEEDS: AreaSeed[] = [
  {
    id: "A1",
    label: "A区",
    name: "东南坡",
    count: 25,
    terrain: "缓坡向东南展开，苗床走向与圃地道路平行",
  },
  {
    id: "A2",
    label: "A区",
    name: "西南坡",
    count: 20,
    terrain: "西南侧缓坡，外围设截水沟与两道防风林带",
  },
  {
    id: "B1",
    label: "B区",
    name: "一号苗床",
    count: 18,
    terrain: "地势平整，砂壤土排水通畅，步道两侧设有喷灌接口",
  },
  {
    id: "B2",
    label: "B区",
    name: "二号苗床",
    count: 17,
    terrain: "南北向苗床，北端靠近蓄水池，南端接炼苗通道",
  },
  {
    id: "C1",
    label: "C区",
    name: "沿河圃地",
    count: 16,
    terrain: "沿河布置，地下水位较高，四周已加高排水沟",
  },
  {
    id: "C2",
    label: "C区",
    name: "北侧缓坡",
    count: 16,
    terrain: "北侧缓坡，日照时长中等，苗床上方覆盖活动遮阴网",
  },
  {
    id: "D1",
    label: "D区",
    name: "林下苗床",
    count: 15,
    terrain: "疏林下育苗，林隙光照均匀，地表铺有防草布",
  },
  {
    id: "D2",
    label: "D区",
    name: "温室过渡区",
    count: 15,
    terrain: "温室与外圃之间的过渡苗床，温湿度自动记录",
  },
  {
    id: "E1",
    label: "E区",
    name: "露地炼苗区",
    count: 14,
    terrain: "露地炼苗区，通风条件良好，按批次分区摆放",
  },
  {
    id: "E2",
    label: "E区",
    name: "南坡观察区",
    count: 14,
    terrain: "南坡日照偏强，设置观察带与对照样行",
  },
  {
    id: "F1",
    label: "F区",
    name: "灌溉试验区",
    count: 14,
    terrain: "灌溉试验区，滴灌与微喷分区布置，水表独立计量",
  },
  {
    id: "F2",
    label: "F区",
    name: "坡顶保留区",
    count: 14,
    terrain: "坡顶保留区，风速较高，外围设置临时挡风设施",
  },
  {
    id: "G1",
    label: "G区",
    name: "新垦苗床",
    count: 17,
    terrain: "新垦苗床，土壤翻耕后已完成两轮曝晒与基质改良",
  },
  {
    id: "G2",
    label: "G区",
    name: "异地观察区",
    count: 1,
    terrain: "异地调入苗木观察区，与常规圃地保持物理隔离",
  },
];

const SPECIES = [
  "杉木",
  "朴树",
  "栾树",
  "马尾松",
  "香樟",
  "湿地松",
  "木荷",
  "枫香",
  "榉树",
  "女贞",
  "酸枣",
  "无患子",
] as const;

const AGES = ["半年生", "1年生", "2年生", "3年生"] as const;
const COUNTS = [80, 120, 160, 200, 260, 300, 340, 400] as const;

const OPENINGS = [
  "当季苗木整体长势整齐，苗床走向与圃地道路基本平行，四周排水沟已清理至设计深度。",
  "本批次苗木出苗均匀，床面平整，步道、围沟与喷灌设施保持完好。",
  "样地土壤为砂壤土，墒情适中，圃地四周无明显杂草与积水滞留。",
  "育苗区已完成本季除草与松土，苗床边缘留有人行检查通道。",
  "本样地处于日常巡查路线内，温湿度、光照与灌溉记录连续完整。",
] as const;

const SAMPLING =
  "本次抽检按照“随机起点、等距取样、边行补样”的方式逐株选样，记录苗高、地径、冠幅、顶芽饱满度、主根长度、侧根数量和叶片色泽，并对病虫害、机械损伤、积水痕迹及遮阴条件进行现场核对。";

const OBSERVATIONS = [
  "总体来看，样地内苗木高度分布较为集中，主干通直，顶芽完整，绝大多数样本达到当季合格苗标准；东侧边行因近日日照偏强，出现少量叶尖发黄和轻微卷叶，已用标牌圈定为观察带，不计入本批出圃数量，待完成补灌、通风和病斑复查后再作判定。",
  "现场随机复查的样株根系舒展，地径与苗高比例协调，仅南端低洼处有零星叶片发黄，未发现检疫性有害生物；苗圃班组已标记该区段，安排排水沟复清和叶面补肥，并在下一次巡查时对比恢复情况。",
  "样地内未见成片枯梢、倒伏或机械损伤，弱苗比例处于当季控制范围内；西北角少量苗木顶芽偏弱，已单独挂牌观察，当前不调整出圃批次，待指标稳定后再由质检员复核确认。",
  "苗木枝叶完整，根系无明显盘根，抽检样本中合格苗比例稳定；边行少量苗木受风面叶片有轻微擦伤，苗圃已加设临时挡风网，并将受损植株移入炼苗区继续观察。",
] as const;

const LONG_TAIL =
  "复核时还应记录连续阴雨后的根系呼吸状况、圃地积水退去时间及遮阴网完整度，并逐株核对影像编号与整改回执；若弱苗比例仍高于控制线，应暂缓出圃并转入炼苗区继续观察。";

function makeDescription(
  code: string,
  area: AreaSeed,
  species: string,
  age: string,
  inspected: number,
  index: number,
): string {
  const opening = OPENINGS[index % OPENINGS.length];
  const observation = OBSERVATIONS[index % OBSERVATIONS.length];
  const long = index > 0 && index % 37 === 0;
  const medium = index % 7 === 0;
  const first = `样地${code}位于${area.label}·${area.name}，${area.terrain}，当季培育${species}${age}苗木。${opening}`;
  const sample = `本次抽检共选取${inspected}株，${SAMPLING}`;

  if (long) {
    return `${first}${sample}${observation}${LONG_TAIL}`;
  }

  if (medium) {
    return `${first}${sample}${observation}`;
  }

  return `${first}${sample}`;
}

function makeActiveSeed(): NurserySample[] {
  const samples: NurserySample[] = [];
  let globalIndex = 0;

  for (const area of AREA_SEEDS) {
    for (let localIndex = 1; localIndex <= area.count; localIndex += 1) {
      const species = SPECIES[(globalIndex * 5 + localIndex) % SPECIES.length];
      const age = AGES[(globalIndex + localIndex) % AGES.length];
      const inspected = COUNTS[(globalIndex * 3 + localIndex) % COUNTS.length];
      const code = `${area.id}-${String(localIndex).padStart(3, "0")}`;
      const hasImage = globalIndex % 11 !== 3;

      samples.push({
        code,
        areaId: area.id,
        areaLabel: area.label,
        areaName: area.name,
        species,
        age,
        inspected,
        description: makeDescription(
          code,
          area,
          species,
          age,
          inspected,
          globalIndex,
        ),
        image: hasImage
          ? `./images/field-${(globalIndex % 5) + 1}.svg`
          : undefined,
        status: "active",
        replaces: code === "G2-001" ? "C3-014" : undefined,
      });
      globalIndex += 1;
    }
  }

  return samples;
}

function makeSourceRecords(active: NurserySample[]): NurserySample[] {
  const exactDuplicates = [active[6], active[54], active[109], active[173], active[211]].map(
    (sample) => ({ ...sample }),
  );

  const retired: NurserySample[] = [
    {
      ...active[28],
      code: "B1-099",
      status: "void",
      description:
        "该样地因圃地调整停止抽检，本记录仅用于历史状态核销，不在当季档案中展示。",
      replaces: undefined,
    },
    {
      ...active[67],
      code: "C3-014",
      areaId: "C3",
      areaLabel: "C区",
      areaName: "旧育苗区",
      status: "replaced",
      description:
        "该样地已由异地观察区替代，原编号与原始说明作废，不得在当季档案中继续使用。",
      replaces: undefined,
    },
    {
      ...active[132],
      code: "E1-088",
      status: "replaced",
      description:
        "该记录已并入替代样地，保留原编号仅作内部追溯，不再参与当季排布。",
      replaces: undefined,
    },
  ];

  return [...active, ...exactDuplicates, ...retired];
}

function contentKey(sample: NurserySample): string {
  return [
    sample.code,
    sample.areaId,
    sample.areaLabel,
    sample.areaName,
    sample.species,
    sample.age,
    sample.inspected,
    sample.description,
    sample.image ?? "",
  ].join("\u001f");
}

function normalize(records: NurserySample[]): {
  samples: NurserySample[];
  duplicateCount: number;
  retiredCount: number;
} {
  const seen = new Set<string>();
  const samples: NurserySample[] = [];
  let duplicateCount = 0;
  let retiredCount = 0;

  for (const sample of records) {
    if (sample.status !== "active") {
      retiredCount += 1;
      continue;
    }

    const key = contentKey(sample);
    if (seen.has(key)) {
      duplicateCount += 1;
      continue;
    }

    seen.add(key);
    samples.push(sample);
  }

  return { samples, duplicateCount, retiredCount };
}

function expandForScale(samples: NurserySample[], scale: ArchiveScale): NurserySample[] {
  if (scale === 1) {
    return samples;
  }

  return samples.flatMap((sample) =>
    [1, 2, 3].map((round) => {
      if (round === 1) {
        return sample;
      }

      return {
        ...sample,
        code: `${sample.code}-R${round}`,
        inspected: sample.inspected + round * 20,
        description: `${sample.description}本卡为当季第${round}轮扩展复核样地，沿用所在作业区域的现场条件，并按本轮实际抽检株数单独登记。`,
        replaces: undefined,
      };
    }),
  );
}

function areaOrder(id: string): number {
  return AREA_SEEDS.findIndex((area) => area.id === id);
}

export function readArchiveScale(
  search = window.location.search,
  hash = window.location.hash,
): ArchiveScale {
  const params = new URLSearchParams(search);
  const raw = [
    params.get("scale"),
    params.get("dataset"),
    params.get("cards"),
    params.get("count"),
    params.get("size"),
    params.get("mode"),
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();

  if (
    /(^|\s)(3|triple|648)(\s|$)/.test(raw) ||
    /triple|scale=3|cards=648|size=648/.test(hash.toLowerCase())
  ) {
    return 3;
  }

  return 1;
}

export function buildArchive(scale: ArchiveScale): ArchiveData {
  const active = makeActiveSeed();
  const source = makeSourceRecords(active);
  const normalized = normalize(source);
  const samples = expandForScale(normalized.samples, scale).sort((left, right) => {
    const areaDifference = areaOrder(left.areaId) - areaOrder(right.areaId);
    return areaDifference || left.code.localeCompare(right.code, "zh-CN");
  });

  const areas = AREA_SEEDS.map((area) => ({
    id: area.id,
    label: area.label,
    name: area.name,
    samples: samples.filter((sample) => sample.areaId === area.id),
  })).filter((area) => area.samples.length > 0);

  return {
    areas,
    samples,
    scale,
    sourceCount: source.length,
    duplicateCount: normalized.duplicateCount,
    retiredCount: normalized.retiredCount,
  };
}
