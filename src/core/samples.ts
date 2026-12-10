import {
  SAMPLE_COUNTS,
  type BeanOption,
  type FilterState,
  type ReviewStatus,
  type RoastBatch,
  type SampleDataset,
  type SampleProfile,
} from "./types.ts";

export const SAMPLE_SEED = 20261211;
export const SEASON_START_DATE = "2026-09-02";
const DATE_SPAN_DAYS = 90;
const BATCHES_PER_DATE_SLOT = 100;

const BEAN_CATALOG: BeanOption[] = [
  { name: "埃塞俄比亚耶加雪菲科契尔G1", origin: "埃塞俄比亚 耶加雪菲", process: "水洗", flavors: ["茉莉", "柠檬", "白茶"] },
  { name: "埃塞俄比亚西达摩古吉罕贝拉", origin: "埃塞俄比亚 西达摩", process: "日晒", flavors: ["蓝莓", "草莓", "红糖"] },
  { name: "哥伦比亚慧兰粉波旁", origin: "哥伦比亚 慧兰", process: "水洗", flavors: ["焦糖", "红苹果", "坚果"] },
  { name: "哥伦比亚蕙兰卡杜拉", origin: "哥伦比亚 蕙兰", process: "蜜处理", flavors: ["蜂蜜", "橙皮", "巧克力"] },
  { name: "巴西喜拉多黄波旁", origin: "巴西 喜拉多", process: "日晒", flavors: ["榛果", "牛奶巧克力", "杏仁"] },
  { name: "巴西塞拉多阿拉比卡", origin: "巴西 塞拉多", process: "半水洗", flavors: ["可可", "花生", "低酸"] },
  { name: "危地马拉安提瓜花神", origin: "危地马拉 安提瓜", process: "水洗", flavors: ["花香", "焦糖", "烟熏可可"] },
  { name: "肯尼亚涅里AA", origin: "肯尼亚 涅里", process: "水洗", flavors: ["黑醋栗", "番茄", "明亮酸质"] },
  { name: "肯尼亚基安布SL28", origin: "肯尼亚 基安布", process: "厌氧发酵", flavors: ["葡萄", "酒感", "热带水果"] },
  { name: "巴拿马瑰夏翡翠庄园", origin: "巴拿马 波魁特", process: "日晒", flavors: ["佛手柑", "白花", "蜜糖"] },
  { name: "印尼曼特宁林东", origin: "印度尼西亚 林东", process: "湿刨法", flavors: ["草本", "黑巧克力", "厚重"] },
  { name: "云南保山小粒卡蒂姆", origin: "中国 云南保山", process: "水洗", flavors: ["柑橘", "红糖", "普洱茶香"] },
  { name: "云南普洱铁皮卡", origin: "中国 云南普洱", process: "蜜处理", flavors: ["桂花", "蜂蜜", "坚果"] },
  { name: "秘鲁卡哈马卡有机", origin: "秘鲁 卡哈马卡", process: "水洗", flavors: ["青苹果", "蔗糖", "柔和"] },
  { name: "洪都拉斯马尔卡拉卡杜艾", origin: "洪都拉斯 马尔卡拉", process: "蜜处理", flavors: ["太妃糖", "橘子", "可可"] },
];

const SHIFTS = ["早班", "中班", "夜班"] as const;
const OPERATORS = ["林砚", "周禾", "陈麦", "苏岚", "何舟", "沈青"] as const;

const LONG_CHECK_PARAGRAPHS = [
  "投豆前已清理上一批残留豆粒，冷却盘、滤网和取样勺均完成清洁，批次纸质流转卡、烤炉任务号与中文豆名标签逐项核对一致。",
  "投豆量使用经校准的台秤称量并保留一位小数，脱水率由投豆量与出炉重量反算，同时用水分仪复测，偏差控制在零点三个百分点以内。",
  "逐分钟温度采样没有缺帧，曲线拐点与人工记录的一爆时间相互吻合，温度探头、风门刻度和转速设定均在当班检查表中签字确认。",
  "长备注中记录的风门调整、转速变化和冷却时长都与烤炉控制器摘要一致，异常处理过程已写入交接事项，下一班可按批次编号直接回查。",
  "杯测由两名烘焙师独立评分后取均值，酸质、甜感、醇厚度、余韵和缺陷项均已记录；本批未发现霉味、涩味、烟熏或发酵过度问题。",
  "多字节中文豆名在标签、台账和屏读播报中均按完整文本保留，未因列宽或快速翻行截断批次身份，归档前再次核对编号、日期与处理法。",
];

function hashString(value: string): number {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function round1(value: number): number {
  return Math.round(value * 10) / 10;
}

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

function dateForIndex(index: number): string {
  const dayOffset = Math.floor(index / BATCHES_PER_DATE_SLOT) % DATE_SPAN_DAYS;
  const date = new Date(`${SEASON_START_DATE}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + dayOffset);
  return date.toISOString().slice(0, 10);
}

function isLongNoteIndex(index: number): boolean {
  return index === 0 || index === 7 || index === 137 || index === 999 || index === 2499 || index % 120 === 0;
}

function buildCurve(rnd: () => number): { curveTemperatures: number[]; peakRiseCpm: number; crackMinute: number; crackTemperatureC: number; developmentSeconds: number } {
  const duration = 12 + Math.floor(rnd() * 3);
  const crackMinute = 8 + Math.floor(rnd() * 3);
  const startTemperature = round1(64 + rnd() * 22);
  const dryingTemperature = round1(96 + rnd() * 10);
  const middleTemperature = round1(145 + rnd() * 9);
  const preCrackTemperature = round1(170 + rnd() * 7);
  const crackTemperature = round1(194 + rnd() * 4.5);
  const endTemperature = round1(crackTemperature + 7 + rnd() * 6);

  const keys = new Map<number, number>([
    [0, startTemperature],
    [2, dryingTemperature],
    [4, middleTemperature],
    [6, preCrackTemperature],
    [crackMinute, crackTemperature],
    [duration, endTemperature],
  ]);
  const keyMinutes = [...keys.keys()].sort((left, right) => left - right);
  const curveTemperatures: number[] = [];
  let previousTemperature = startTemperature;

  for (let minute = 0; minute <= duration; minute += 1) {
    let temperature: number;
    if (keys.has(minute)) {
      temperature = keys.get(minute) as number;
    } else {
      const nextKey = keyMinutes.find((candidate) => candidate > minute) ?? duration;
      const previousKey = [...keyMinutes].reverse().find((candidate) => candidate < minute) ?? 0;
      const from = keys.get(previousKey) ?? startTemperature;
      const to = keys.get(nextKey) ?? endTemperature;
      const ratio = (minute - previousKey) / Math.max(1, nextKey - previousKey);
      temperature = from + (to - from) * ratio + (rnd() - 0.5) * 0.7;
      temperature = Math.max(previousTemperature + 0.2, round1(temperature));
    }
    temperature = round1(Math.min(225, Math.max(20, temperature)));
    curveTemperatures.push(temperature);
    previousTemperature = temperature;
  }

  const peakRiseCpm = round1(
    Math.max(
      0,
      ...curveTemperatures.map((temperature, index) =>
        index === 0 ? 0 : Math.max(0, temperature - (curveTemperatures[index - 1] ?? temperature)),
      ),
    ),
  );
  return {
    curveTemperatures,
    peakRiseCpm,
    crackMinute,
    crackTemperatureC: crackTemperature,
    developmentSeconds: (duration - crackMinute) * 60,
  };
}

function buildNote(options: {
  batchIndex: number;
  bean: BeanOption;
  greenWeightKg: number;
  dehydrationRatePct: number;
  flavorScore: number;
  curveSummary: string;
  operator: string;
  longNote: boolean;
  rnd: () => number;
}): string {
  const { batchIndex, bean, greenWeightKg, dehydrationRatePct, flavorScore, curveSummary, operator, longNote, rnd } = options;
  const moisture = round2(10.8 + rnd() * 2.4);
  const coolingMinutes = 4 + Math.floor(rnd() * 4);
  const airFlow = ["中火偏小风门", "风门逐步开大", "保持风门三格", "一爆后收小风门"];
  const base = [
    `${operator}当班核对批次流转记录：本批为${bean.origin}的${bean.name}，采用${bean.process}处理，投豆量${greenWeightKg.toFixed(1)}千克。`,
    `称重与脱水计算完成，脱水率${dehydrationRatePct.toFixed(1)}%，出炉豆重按同一台秤复核，水分仪读数约${moisture.toFixed(2)}%。`,
    `${curveSummary}；一爆前后采用${airFlow[Math.floor(rnd() * airFlow.length)]}，出炉后冷却${coolingMinutes}分钟，豆温降至可装袋范围。`,
    `杯测风味评分${flavorScore.toFixed(1)}分，主要表现为${bean.flavors.join("、")}；干香、湿香与杯测残渣均已记录，建议后续按该曲线复烘小样。`,
    `记录序号${String(batchIndex + 1).padStart(5, "0")}，固定种子生成，重开后编号、曲线与备注一致。`,
  ].join("");

  if (!longNote) {
    return base;
  }
  return `${base}${LONG_CHECK_PARAGRAPHS.join("")}`;
}

export function createBatch(index: number): RoastBatch {
  const rnd = mulberry32(hashString(`roast-review-sample-v1:${SAMPLE_SEED}:${index}`));
  const catalogIndex = (index * 3 + Math.floor(rnd() * BEAN_CATALOG.length)) % BEAN_CATALOG.length;
  const bean = BEAN_CATALOG[catalogIndex] as BeanOption;
  const greenWeightKg = round1(8 + rnd() * 16);
  const dehydrationRatePct = round1(10.5 + rnd() * 5.5);
  const roastedWeightKg = round2(greenWeightKg * (1 - dehydrationRatePct / 100));
  const flavorScore = round1(82 + rnd() * 13);
  const curveData = buildCurve(rnd);
  const date = dateForIndex(index);
  const compactDate = date.replaceAll("-", "");
  const id = `RB-${compactDate}-${String(index + 1).padStart(5, "0")}`;
  const curveSummary =
    `逐分钟豆温${curveData.curveTemperatures[0]?.toFixed(0)}→${curveData.curveTemperatures.at(-1)?.toFixed(0)}℃，` +
    `峰值升温${curveData.peakRiseCpm.toFixed(1)}℃/min，第${curveData.crackMinute}分钟一爆${curveData.crackTemperatureC.toFixed(1)}℃，发展${curveData.developmentSeconds}秒`;
  const longNote = isLongNoteIndex(index);
  const note = buildNote({
    batchIndex: index,
    bean,
    greenWeightKg,
    dehydrationRatePct,
    flavorScore,
    curveSummary,
    operator: OPERATORS[Math.floor(rnd() * OPERATORS.length)] as string,
    longNote,
    rnd,
  });

  return {
    id,
    date,
    beanName: bean.name,
    origin: bean.origin,
    process: bean.process,
    shift: SHIFTS[Math.floor(rnd() * SHIFTS.length)] as string,
    operator: OPERATORS[Math.floor(rnd() * OPERATORS.length)] as string,
    greenWeightKg,
    roastedWeightKg,
    dehydrationRatePct,
    flavorScore,
    flavorNotes: bean.flavors,
    curveTemperatures: curveData.curveTemperatures,
    peakRiseCpm: curveData.peakRiseCpm,
    crackMinute: curveData.crackMinute,
    crackTemperatureC: curveData.crackTemperatureC,
    developmentSeconds: curveData.developmentSeconds,
    curveSummary,
    note,
    longNote,
  };
}

export function buildDataset(profile: SampleProfile): SampleDataset {
  const count = SAMPLE_COUNTS[profile];
  const batches = Array.from({ length: count }, (_, index) => createBatch(index));
  const dates = [...new Set(batches.map((batch) => batch.date))].sort();
  const processOptions = [...new Set(BEAN_CATALOG.map((bean) => bean.process))];
  return {
    profile,
    seed: SAMPLE_SEED,
    count,
    dates,
    beanOptions: BEAN_CATALOG.map((bean) => ({ ...bean, flavors: [...bean.flavors] })),
    processOptions,
    batches,
    longNoteCount: batches.filter((batch) => batch.note.length >= 300).length,
  };
}

export function filterBatches(
  batches: readonly RoastBatch[],
  filters: FilterState,
  statuses?: ReadonlyMap<string, ReviewStatus>,
): RoastBatch[] {
  return batches.filter((batch) => {
    if (filters.date !== "all" && batch.date !== filters.date) return false;
    if (filters.bean !== "all" && batch.beanName !== filters.bean) return false;
    if (filters.process !== "all" && batch.process !== filters.process) return false;
    if (filters.status !== "all" && (statuses?.get(batch.id) ?? "pending") !== filters.status) return false;
    return true;
  });
}

export function parseSampleProfile(raw: string | null): SampleProfile {
  switch (raw) {
    case "empty":
    case "none":
    case "0":
      return "empty";
    case "single":
    case "one":
    case "1":
      return "single";
    case "triple":
    case "3x":
    case "scale3x":
    case "large":
    case "9000":
      return "triple";
    case "base":
    case "standard":
    case "thousands":
    case "3000":
    default:
      return "base";
  }
}
