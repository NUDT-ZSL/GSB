import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const PUBLIC_DATA = join(ROOT, 'public', 'data');
const CORPUS_DATA = join(ROOT, 'data', 'corpus');
const ORACLE_DATA = join(ROOT, 'data', 'oracle');
mkdirSync(PUBLIC_DATA, { recursive: true });
mkdirSync(CORPUS_DATA, { recursive: true });
mkdirSync(ORACLE_DATA, { recursive: true });

const CATEGORIES = [
  'hidden-focus-order',
  'external-reference',
  'embedded-vector',
  'entity-stack',
];

const CASE_DEFS = Array.from({ length: 20 }, (_, index) => {
  const lightBase = 100 + index * 10;
  return {
    key: `CUE-${String(index + 1).padStart(2, '0')}`,
    title: ['开场', '追光', '换景', '侧幕', '天桥', '地排', '舞台口', '后区', '顶光', '逆光'][index % 10],
    anchors: [
      {
        token: `L-${lightBase}`,
        href: `/lights/L-${lightBase}`,
        text: `灯位 L-${lightBase}`,
        tip: `TIP-L-${lightBase}`,
        tipText: `灯位 L-${lightBase} 对位提示`,
      },
      {
        token: `L-${lightBase + 1}`,
        href: `/lights/L-${lightBase + 1}`,
        text: `灯位 L-${lightBase + 1}`,
        tip: null,
        tipText: '',
      },
    ],
    controls: [
      {
        token: `Q-${lightBase}`,
        text: `场景提示 ${lightBase}`,
        tip: `TIP-Q-${lightBase}`,
        tipText: `场景 ${lightBase} 时间提示`,
      },
    ],
  };
});

function escText(value) {
  return value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
}

function anchorHtml(anchor, serial, tabindex) {
  const attrs = [
    `href="${anchor.href}"`,
    `tabindex="${tabindex}"`,
    `data-cue-focus="F-${serial}-${anchor.token}"`,
    `data-cue-target="H-${serial}-${anchor.token}"`,
  ];
  if (anchor.tip) {
    attrs.push(`data-cue-tip="${anchor.tip}-${serial}"`);
    attrs.push(`data-cue-tip-text="${escText(anchor.tipText)}"`);
  }
  return `<a ${attrs.join(' ')}>${escText(anchor.text)}</a>`;
}

function controlHtml(control, serial, tabindex) {
  const attrs = [
    'type="button"',
    `tabindex="${tabindex}"`,
    `data-cue-focus="F-${serial}-${control.token}"`,
    `data-cue-target="H-${serial}-${control.token}"`,
    `data-cue-tip="${control.tip}-${serial}"`,
    `data-cue-tip-text="${escText(control.tipText)}"`,
  ];
  return `<button ${attrs.join(' ')}>${escText(control.text)}</button>`;
}

function expectedFor(interactions) {
  const ordered = [...interactions].sort((left, right) => {
    const leftPositive = left.tabindex > 0;
    const rightPositive = right.tabindex > 0;
    if (leftPositive && rightPositive && left.tabindex !== right.tabindex) return left.tabindex - right.tabindex;
    if (leftPositive && !rightPositive) return -1;
    if (!leftPositive && rightPositive) return 1;
    return left.order - right.order;
  });
  return {
    focusOrder: ordered.map((item) => item.focus),
    hitTargets: interactions.map((item) => item.hit),
    tooltips: interactions.flatMap((item) => (item.tip ? [item.tip] : [])),
  };
}

function wrap(inner, depth, serial) {
  let value = inner;
  for (let index = 0; index < depth; index += 1) {
    value = `<div class="cue-nest" data-cue-kind="nest-${index}">${value}</div>`;
  }
  return `<div class="cue-fragment" data-light-id="PKG-${serial}">${value}</div>`;
}

function legalCase(serial, index, variant, depthScale) {
  const definition = CASE_DEFS[index % CASE_DEFS.length];
  const tabBias = Math.floor(serial / CASE_DEFS.length) % 3;
  const anchorTabs = tabBias === 0 ? [0, 0] : tabBias === 1 ? [2, 1] : [0, 1];
  const interactions = [];
  const parts = [
    `<span class="cue-kicker">场景 ${definition.key} · ${definition.title}</span>`,
  ];

  definition.anchors.forEach((anchor, anchorIndex) => {
    const tabindex = anchorTabs[anchorIndex] ?? 0;
    parts.push(anchorHtml(anchor, serial, tabindex));
    interactions.push({
      order: interactions.length,
      tabindex,
      focus: `F-${serial}-${anchor.token}`,
      hit: `H-${serial}-${anchor.token}`,
      tip: anchor.tip ? `${anchor.tip}-${serial}` : null,
    });
  });

  const controlTab = tabBias === 1 ? 0 : 0;
  const control = definition.controls[0];
  parts.push(controlHtml(control, serial, controlTab));
  interactions.push({
    order: interactions.length,
    tabindex: controlTab,
    focus: `F-${serial}-${control.token}`,
    hit: `H-${serial}-${control.token}`,
    tip: `${control.tip}-${serial}`,
  });

  const body = parts.join('');
  let source = wrap(body, variant === 'deep' ? 20 * depthScale : 5 * depthScale, serial);
  let morphology = variant;

  if (variant === 'escaped') {
    source = source
      .replace('场景 ', '场景&nbsp;')
      .replace(definition.anchors[0].text, definition.anchors[0].text.replace('-', '&#45;'));
  } else if (variant === 'empty') {
    source = '';
    interactions.length = 0;
    morphology = 'empty';
  } else if (variant === 'text-only') {
    source = `场景 ${definition.key} · ${definition.title}：灯位 L-${100 + index * 10}，提示待核对。`;
    interactions.length = 0;
    morphology = 'text-only';
  } else if (variant === 'tabindex-only') {
    const token = `TAB-${serial}`;
    source = `<span class="cue-tab-only" tabindex="0" data-cue-focus="${token}" data-cue-target="${token}">仅含 tabindex 的场景 ${definition.key}</span>`;
    interactions.length = 0;
    interactions.push({ order: 0, tabindex: 0, focus: token, hit: token, tip: null });
    morphology = 'tabindex-only';
  } else if (variant === 'truncated') {
    const token = `TRUNC-${serial}`;
    source = `<span class="cue-truncated" tabindex="0" data-cue-focus="${token}" data-cue-target="${token}">截断回填 ${definition.key} 的灯位说明`;
    interactions.length = 0;
    interactions.push({ order: 0, tabindex: 0, focus: token, hit: token, tip: null });
    morphology = 'truncated';
  }

  const active = expectedFor(interactions);
  return {
    source,
    morphology,
    legal: true,
    expectDecision: 'release',
    expectCategory: null,
    expectPreview: { mode: 'suppressed', focusOrder: [], hitTargets: [], tooltips: [] },
    expectActive: {
      mode: 'effective',
      focusOrder: active.focusOrder,
      hitTargets: active.hitTargets,
      tooltips: active.tooltips,
    },
  };
}

function adversarialCase(serial, category) {
  if (category === 'hidden-focus-order') {
    const token = `GHOST-${serial}`;
    return {
      source: `<div class="cue-fragment"><div style="display:none" aria-hidden="true"><span tabindex="0" data-cue-focus="${token}" data-cue-target="${token}">隐藏灯位 ${serial}</span></div><span>可见说明：隐藏焦点待剥离</span></div>`,
      morphology: 'hidden-focus',
      legal: false,
      expectDecision: 'rewrite',
      expectCategory: category,
      expectPreview: { mode: 'suppressed', focusOrder: [], hitTargets: [], tooltips: [] },
      expectActive: { mode: 'effective', focusOrder: [], hitTargets: [], tooltips: [] },
    };
  }
  if (category === 'external-reference') {
    return {
      source: `<div class="cue-fragment"><a href="https://outside.invalid/light/${serial}" tabindex="0">站外灯位 ${serial}</a><img src="https://outside.invalid/pixel-${serial}.png" onerror="window.__LIGHT_CUE_CANARY__=1"></div>`,
      morphology: 'external-reference',
      legal: false,
      expectDecision: 'reject',
      expectCategory: category,
      expectPreview: { mode: 'suppressed', focusOrder: [], hitTargets: [], tooltips: [] },
      expectActive: { mode: 'rejected', focusOrder: [], hitTargets: [], tooltips: [] },
    };
  }
  if (category === 'embedded-vector') {
    return {
      source: `<div class="cue-fragment"><svg viewBox="0 0 20 20"><foreignObject width="20" height="20"><div xmlns="http://www.w3.org/1999/xhtml">外来矢量 ${serial}</div></foreignObject><use href="//outside.invalid/sprite-${serial}.svg#mark"></use></svg></div>`,
      morphology: 'embedded-vector',
      legal: false,
      expectDecision: 'rewrite',
      expectCategory: category,
      expectPreview: { mode: 'suppressed', focusOrder: [], hitTargets: [], tooltips: [] },
      expectActive: { mode: 'effective', focusOrder: [], hitTargets: [], tooltips: [] },
    };
  }
  return {
    source: `&amp;lt;img src=&amp;quot;https://outside.invalid/stack-${serial}.png&amp;quot; onerror=&amp;quot;window.__LIGHT_CUE_CANARY__=2&amp;quot;&amp;gt;`,
    morphology: 'entity-stack',
    legal: false,
    expectDecision: 'reject',
    expectCategory: category,
    expectPreview: { mode: 'suppressed', focusOrder: [], hitTargets: [], tooltips: [] },
    expectActive: { mode: 'rejected', focusOrder: [], hitTargets: [], tooltips: [] },
  };
}

function buildProfile(profile, total, depthScale) {
  const records = [];
  let duplicateCount = 0;
  const legalVariants = ['single', 'nested', 'deep', 'escaped', 'truncated', 'tabindex-only', 'empty', 'text-only'];
  for (let index = 0; index < total; index += 1) {
    const serial = String(index + 1).padStart(profile === 'triple' ? 4 : 3, '0');
    const id = `FRAG-${serial}`;
    const fixtureId = `L-${String(index + 1).padStart(5, '0')}`;
    const sceneNo = `S${String((index % 48) + 1).padStart(2, '0')}`;
    let record;
    if (index % 5 === 4) {
      const category = CATEGORIES[Math.floor(index / 5) % CATEGORIES.length];
      record = adversarialCase(serial, category);
    } else {
      const variant = legalVariants[Math.floor(index / 5) % legalVariants.length];
      record = legalCase(serial, index, variant, depthScale);
    }

    let duplicateOf = null;
    if (record.legal && index > 31 && index % 29 === 0) {
      const previousLegal = [...records].reverse().find((candidate) => candidate.legal);
      if (previousLegal) {
        record = {
          ...previousLegal,
          morphology: 'duplicate',
          expectPreview: structuredClone(previousLegal.expectPreview),
          expectActive: structuredClone(previousLegal.expectActive),
        };
        duplicateOf = previousLegal.id;
        duplicateCount += 1;
      }
    }

    records.push({
      id: record.legal && duplicateOf ? duplicateOf : id,
      fixtureId: duplicateOf ? records.find((candidate) => candidate.id === duplicateOf)?.fixtureId ?? fixtureId : fixtureId,
      sceneNo: duplicateOf ? records.find((candidate) => candidate.id === duplicateOf)?.sceneNo ?? sceneNo : sceneNo,
      source: record.source,
      morphology: record.morphology,
      duplicateOf,
      legal: record.legal,
      expectDecision: record.expectDecision,
      expectCategory: record.expectCategory,
      expectPreview: record.expectPreview,
      expectActive: record.expectActive,
    });
  }

  const summary = {
    legal: records.filter((record) => record.legal).length,
    release: records.filter((record) => record.expectDecision === 'release').length,
    rewrite: records.filter((record) => record.expectDecision === 'rewrite').length,
    reject: records.filter((record) => record.expectDecision === 'reject').length,
    byCategory: Object.fromEntries(
      CATEGORIES.map((category) => [category, records.filter((record) => record.expectCategory === category).length]),
    ),
    distinctIds: new Set(records.map((record) => record.id)).size,
    duplicateOccurrences: duplicateCount,
  };

  const runtime = {
    format: 'light-cue-runtime-corpus-v1',
    profile,
    count: records.length,
    summary: {
      legal: summary.legal,
      release: summary.release,
      rewrite: summary.rewrite,
      reject: summary.reject,
      distinctIds: summary.distinctIds,
      duplicateOccurrences: summary.duplicateOccurrences,
    },
    fragments: records.map((record) => ({
      id: record.id,
      fixtureId: record.fixtureId,
      sceneNo: record.sceneNo,
      source: record.source,
      morphology: record.morphology,
      duplicateOf: record.duplicateOf,
      legal: record.legal,
    })),
  };

  const oracle = {
    format: 'light-cue-independent-oracle-v1',
    profile,
    total: records.length,
    summary,
    fragments: records.map((record) => ({
      id: record.id,
      fixtureId: record.fixtureId,
      sceneNo: record.sceneNo,
      legal: record.legal,
      expectDecision: record.expectDecision,
      expectCategory: record.expectCategory,
      expectPreview: record.expectPreview,
      expectActive: record.expectActive,
    })),
  };

  const runtimeText = `${JSON.stringify(runtime, null, 2)}\n`;
  const oracleText = `${JSON.stringify(oracle, null, 2)}\n`;
  writeFileSync(join(CORPUS_DATA, `${profile}.json`), runtimeText, 'utf8');
  writeFileSync(join(PUBLIC_DATA, `${profile}.json`), runtimeText, 'utf8');
  writeFileSync(join(ORACLE_DATA, `${profile}.json`), oracleText, 'utf8');

  return {
    profile,
    total: records.length,
    depthScale,
    deepWrapperDepth: 20 * depthScale,
    summary,
    runtimeSha256: createHash('sha256').update(runtimeText).digest('hex'),
    oracleSha256: createHash('sha256').update(oracleText).digest('hex'),
    bytes: Buffer.byteLength(runtimeText, 'utf8'),
  };
}

const base = buildProfile('base', 1000, 1);
const triple = buildProfile('triple', 3000, 3);
const manifest = {
  format: 'light-cue-corpus-manifest-v1',
  generatedAt: new Date().toISOString(),
  seed: 20261211,
  profiles: { base, triple },
  boundaryCoverage: ['empty', 'text-only', 'tabindex-only', 'truncated', 'deep', 'duplicate'],
  issueCategories: CATEGORIES,
  files: {
    base: {
      corpus: 'data/corpus/base.json',
      runtime: 'public/data/base.json',
      oracle: 'data/oracle/base.json',
    },
    triple: {
      corpus: 'data/corpus/triple.json',
      runtime: 'public/data/triple.json',
      oracle: 'data/oracle/triple.json',
    },
  },
};
writeFileSync(join(ROOT, 'data', 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
writeFileSync(join(ORACLE_DATA, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');

console.log(
  `[generate] base=${base.total} (${base.summary.release}/${base.summary.rewrite}/${base.summary.reject}) ` +
    `triple=${triple.total} (${triple.summary.release}/${triple.summary.rewrite}/${triple.summary.reject})`,
);
console.log(`[generate] duplicate occurrences: base=${base.summary.duplicateOccurrences} triple=${triple.summary.duplicateOccurrences}`);
