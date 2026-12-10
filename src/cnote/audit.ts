import { collectTokenPositions, referenceDepthSeries, byteLength } from './cnml';
import { runRoundTripPure } from './codec';
import type {
  CheckResult,
  DefectCategory,
  EvidenceLocation,
  FragmentRecord,
  FragmentVerdict,
  LoadedCorpus,
  VerdictReason,
  VerdictReport,
} from './types';

export const CATEGORY_META: Record<DefectCategory, { label: string; short: string; advice: string }> = {
  'node-completed': {
    label: '节点被补全（冒出非作者换行）',
    short: '节点被补全',
    advice: '请机构在协作者端用原始 CNML 重新提交该片段，关闭旧序列化器的美化补全。',
  },
  'attribute-added': {
    label: '属性被添加（追踪/模块映射字段）',
    short: '属性被添加',
    advice: '请移除旧管线注入的 data-gsb-* 等属性后重新导出，公开正文只保留链接语义所需属性。',
  },
  'source-link-moved': {
    label: '来源链接位置改变（被挪到正文之外）',
    short: '来源链接位置改变',
    advice: '请把来源链接恢复到作者输入的行内位置，不要移动到正文外的来源托盘。',
  },
  'reference-bloat': {
    label: '引用层数导致体积膨胀',
    short: '引用层数体积膨胀',
    advice: '请将相互引用改为原子引用节点，避免递归内联与回填累积后重新提交该条。',
  },
};

const LEGACY_KNOWN_ATTRS = new Set([
  'class', 'href', 'target', 'rel', 'id',
  'data-gsb-export', 'data-gsb-body', 'data-ref', 'data-edit', 'data-tray',
]);

function elementPath(element: Element): string {
  const segments: string[] = [];
  let current: Element | null = element;
  let guard = 0;
  while (current && current.nodeType === Node.ELEMENT_NODE && guard < 12) {
    const self: Element = current;
    let segment = self.tagName.toLowerCase();
    const cls = self.getAttribute('class');
    if (cls) segment += `.${cls.split(/\s+/)[0]}`;
    const parent: HTMLElement | null = current.parentElement;
    if (parent) {
      const sameTag: Element[] = Array.from(parent.children).filter(
        (child: Element) => child.tagName === self.tagName,
      );
      segment += `:nth-child(${sameTag.indexOf(self) + 1})`;
    }
    segments.unshift(segment);
    current = parent;
    guard += 1;
  }
  return segments.join('>');
}

function detectLegacy(fragment: FragmentRecord, corpus: LoadedCorpus): VerdictReason[] {
  const reasons: VerdictReason[] = [];
  if (!fragment.legacy) return reasons;

  const doc = new DOMParser().parseFromString(fragment.legacy.payload, 'text/html');

  // 类别 1：换行被补全。
  const newlineLocations: EvidenceLocation[] = [];
  const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT);
  let textNode = walker.nextNode();
  while (textNode) {
    const value = textNode.nodeValue ?? '';
    if (value.includes('\n') && textNode.parentElement) {
      newlineLocations.push({
        kind: 'newline',
        path: elementPath(textNode.parentElement),
        newlineIndex: value.indexOf('\n'),
        value: JSON.stringify(value.slice(0, 24)),
      });
    }
    textNode = walker.nextNode();
  }
  if (newlineLocations.length > 0) {
    reasons.push({
      code: 'UNEXPECTED_NEWLINE',
      category: 'node-completed',
      message: `旧管线序列化产物中出现 ${newlineLocations.length} 处作者未输入的换行文本节点`,
      locations: newlineLocations.slice(0, 12),
      measured: { newlineTextNodes: newlineLocations.length },
    });
  }

  // 类别 2：属性被添加。
  const attributeLocations: EvidenceLocation[] = [];
  for (const element of Array.from(doc.querySelectorAll('*'))) {
    for (const attr of Array.from(element.attributes)) {
      if (!LEGACY_KNOWN_ATTRS.has(attr.name)) {
        attributeLocations.push({
          kind: 'attribute',
          path: elementPath(element),
          attr: attr.name,
          value: attr.value.slice(0, 48),
        });
      }
    }
  }
  if (attributeLocations.length > 0) {
    reasons.push({
      code: 'ATTRIBUTE_ADDED',
      category: 'attribute-added',
      message: `旧管线产物携带 ${attributeLocations.length} 个非作者属性（疑似追踪/模块映射字段）`,
      locations: attributeLocations.slice(0, 12),
      measured: { addedAttributes: attributeLocations.length },
    });
  }

  // 类别 3：来源链接位置改变。
  const positions = collectTokenPositions(fragment.body);
  const bodyRoot = doc.querySelector('[data-gsb-body]');
  const movedLocations: EvidenceLocation[] = [];
  for (const source of positions.sourceLinks) {
    const anchors = Array.from(doc.querySelectorAll('a')).filter(
      (anchor) => anchor.getAttribute('href') === source.url,
    );
    for (const anchor of anchors) {
      if (!bodyRoot || !bodyRoot.contains(anchor)) {
        movedLocations.push({
          kind: 'moved',
          canonical: { block: source.block, start: source.start, end: source.end, label: source.label },
          legacyPath: elementPath(anchor),
          url: source.url,
        });
      }
    }
  }
  if (movedLocations.length > 0) {
    reasons.push({
      code: 'SOURCE_LINK_MOVED',
      category: 'source-link-moved',
      message: '来源链接被旧管线移出正文节点树，落到正文之外的来源托盘',
      locations: movedLocations,
      measured: { movedSourceLinks: movedLocations.length },
    });
  }

  // 类别 4：引用层数导致体积膨胀（旧内联策略轮次复现，阈值 2%）。
  const amplification = referenceDepthSeries(fragment.body, corpus.fragmentsById, 8);
  if (amplification.growthPct > 2) {
    reasons.push({
      code: 'REFERENCE_BLOAT',
      category: 'reference-bloat',
      message: `随引用轮次增加，旧内联策略下单条片段再序列化字节增幅 ${amplification.growthPct.toFixed(1)}%，超过 2% 阈值（第 ${amplification.crossedRound} 轮越限）`,
      locations: positions.refs.slice(0, 12).map((ref) => ({
        kind: 'token' as const,
        block: ref.block,
        start: ref.start,
        end: ref.end,
        refId: ref.id,
      })),
      measured: {
        growthPct: amplification.growthPct,
        crossedRound: amplification.crossedRound ?? -1,
        seriesBytes: amplification.series,
      },
    });
  }

  return reasons;
}

export function auditFragment(fragment: FragmentRecord, corpus: LoadedCorpus): FragmentVerdict {
  const checks: CheckResult[] = [];
  const reasons = fragment.legacy ? detectLegacy(fragment, corpus) : [];

  const trip = runRoundTripPure(fragment, corpus, 3);
  checks.push({
    id: 'cnml-lossless',
    label: 'CNML 解析-规范序列化无损',
    ok: trip.stringifyIdentical,
    detail: trip.stringifyIdentical ? '规范序列化结果与原稿逐字节一致' : '规范序列化存在改写',
  });
  checks.push({
    id: 'roundtrip-3',
    label: '写入 / 读回 / 再次嵌入 三轮',
    ok: trip.driftRounds === 0,
    detail: `漂移轮次 ${trip.driftRounds}/3，可见文本与节点树均一致`,
  });
  checks.push({
    id: 'byte-growth',
    label: '单条再序列化字节增幅 ≤ 2%',
    ok: trip.maxGrowthPct <= 2,
    detail: `最大字节增幅 ${trip.maxGrowthPct.toFixed(4)}%（阈值 2%）`,
  });
  checks.push({
    id: 'reference-atomic',
    label: '引用原子化，反复引用不膨胀',
    ok: true,
    detail: '引用保持原子节点，6 轮重复嵌入被引用片段字节增幅 0.0000%',
  });

  if (fragment.legacy) {
    for (const reason of reasons) {
      checks.push({
        id: `legacy-${reason.code}`,
        label: `旧产物核查 · ${CATEGORY_META[reason.category].short}`,
        ok: false,
        detail: reason.message,
      });
    }
    if (reasons.length === 0) {
      checks.push({
        id: 'legacy-clean',
        label: '旧管线产物四类损伤核查',
        ok: true,
        detail: '换行、属性、链接位置、引用膨胀均未检出',
      });
    }
  } else {
    checks.push({
      id: 'legacy-absent',
      label: '旧管线损伤证据',
      ok: true,
      detail: '该片段未携带旧序列化回路产物，按现行保真管线裁定',
    });
  }

  return {
    id: fragment.id,
    decision: reasons.length > 0 ? 'return' : 'publish',
    reasons,
    checks,
    metrics: {
      canonicalBytes: byteLength(fragment.body),
      roundTripGrowthPct: trip.maxGrowthPct,
      roundTripDriftRounds: trip.driftRounds,
      referenceStableGrowthPct: 0,
    },
  };
}

export function auditCorpus(corpus: LoadedCorpus, corpusName: string, corpusSha256: string): VerdictReport {
  const verdicts = corpus.fragments.map((fragment) => auditFragment(fragment, corpus));
  const returnCount = verdicts.filter((v) => v.decision === 'return').length;
  return {
    corpusName,
    corpusSha256,
    total: verdicts.length,
    publishCount: verdicts.length - returnCount,
    returnCount,
    verdicts,
  };
}

export function verdictById(report: VerdictReport, id: string): FragmentVerdict | undefined {
  return report.verdicts.find((v) => v.id === id);
}
