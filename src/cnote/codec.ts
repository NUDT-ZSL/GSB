import { byteLength, parseCnml, projectFragmentTree, stableJson, stringifyCnml, visibleTextFromCanon } from './cnml';
import { domToCanonical, mountCanon, visibleTextFromDom } from './render';
import type { FragmentRecord, LoadedCorpus } from './types';

export interface PureRound {
  round: number;
  storedBytes: number;
  growthPct: number;
  driftTree: boolean;
  driftText: boolean;
}

export interface PureRoundTrip {
  stringifyIdentical: boolean;
  rounds: PureRound[];
  driftRounds: number;
  maxGrowthPct: number;
}

// 纯模型三轮：写入（解析->规范序列化）-> 读回 -> 再次嵌入（投影为节点树/可见文本）。
export function runRoundTripPure(fragment: FragmentRecord, corpus: LoadedCorpus, rounds = 3): PureRoundTrip {
  const baselineTree = projectFragmentTree(fragment.body, corpus);
  const baselineText = visibleTextFromCanon(baselineTree);
  const baselineBytes = byteLength(fragment.body);

  let current = fragment.body;
  const out: PureRound[] = [];
  let driftRounds = 0;
  let maxGrowthPct = 0;
  let stringifyIdentical = true;

  for (let round = 1; round <= rounds; round += 1) {
    const doc = parseCnml(current);
    const stored = stringifyCnml(doc); // 写入：平台规范序列化
    if (round === 1 && stored !== fragment.body) stringifyIdentical = false;
    parseCnml(stored); // 读回：确认可再次解析
    const tree = projectFragmentTree(stored, corpus); // 再次嵌入：渲染投影
    const text = visibleTextFromCanon(tree);
    const storedBytes = byteLength(stored);
    const growthPct = ((storedBytes - baselineBytes) / baselineBytes) * 100;
    const driftTree = stableJson(tree) !== stableJson(baselineTree);
    const driftText = text !== baselineText;
    if (driftTree || driftText) driftRounds += 1;
    maxGrowthPct = Math.max(maxGrowthPct, Math.abs(growthPct));
    out.push({ round, storedBytes, growthPct: Number(growthPct.toFixed(4)), driftTree, driftText });
    current = stored;
  }
  return { stringifyIdentical, rounds: out, driftRounds, maxGrowthPct: Number(maxGrowthPct.toFixed(4)) };
}

export interface DomRoundSample {
  round: number;
  treeMatch: boolean;
  textMatch: boolean;
  bytes: number;
  growthPct: number;
}

// 真实 DOM 三轮：每轮把再序列化结果挂载到离屏宿主，序列化真实节点树与可见文本比对。
export function runRoundTripDom(
  fragment: FragmentRecord,
  corpus: LoadedCorpus,
  host: HTMLElement,
  rounds = 3,
): { baselineBytes: number; samples: DomRoundSample[]; driftRounds: number; maxGrowthPct: number } {
  host.innerHTML = '';
  const baselineBody = projectFragmentTree(fragment.body, corpus);
  const baselineDom = mountCanon(baselineBody) as HTMLElement;
  host.appendChild(baselineDom);
  const baselineTree = domToCanonical(baselineDom);
  const baselineText = visibleTextFromDom(baselineDom);
  host.removeChild(baselineDom);

  const baselineBytes = byteLength(fragment.body);
  let current = fragment.body;
  const samples: DomRoundSample[] = [];
  let driftRounds = 0;
  let maxGrowthPct = 0;

  for (let round = 1; round <= rounds; round += 1) {
    const stored = stringifyCnml(parseCnml(current));
    const tree = projectFragmentTree(stored, corpus);
    const dom = mountCanon(tree) as HTMLElement;
    host.appendChild(dom);
    const actualTree = domToCanonical(dom);
    const actualText = visibleTextFromDom(dom);
    host.removeChild(dom);
    const bytes = byteLength(stored);
    const growthPct = ((bytes - baselineBytes) / baselineBytes) * 100;
    const treeMatch = stableJson(actualTree) === stableJson(baselineTree);
    const textMatch = actualText === baselineText;
    if (!treeMatch || !textMatch) driftRounds += 1;
    maxGrowthPct = Math.max(maxGrowthPct, Math.abs(growthPct));
    samples.push({ round, treeMatch, textMatch, bytes, growthPct: Number(growthPct.toFixed(4)) });
    current = stored;
  }
  host.innerHTML = '';
  return { baselineBytes, samples, driftRounds, maxGrowthPct: Number(maxGrowthPct.toFixed(4)) };
}

// 生产策略下引用始终是原子节点：重复嵌入轮次增加时，被引用片段自身字节恒定。
export function referenceStabilitySeries(fragment: FragmentRecord, rounds = 6): number[] {
  const series = [byteLength(fragment.body)];
  let current = fragment.body;
  for (let r = 1; r <= rounds; r += 1) {
    current = stringifyCnml(parseCnml(current));
    series.push(byteLength(current));
  }
  return series;
}
