import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const policy = JSON.parse(readFileSync(resolve(root, "policy/evaluation-policy.json"), "utf8"));
const sequence = JSON.parse(readFileSync(resolve(root, "policy/usage-sequence.json"), "utf8"));

function mulberry32(seed) {
  let state = seed >>> 0;
  return function random() {
    state = (state + 0x6d2b79f5) >>> 0;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

const palette = ["#0f4c81", "#1f7a8c", "#2a9d8f", "#b08900", "#b45309", "#7a2e2e", "#4338ca", "#0f766e"];
const textLabels = [
  "图幅编号", "等高线注记", "比例尺", "水系走向", "测绘点位", "图层叠加", "会议评审",
  "共享链接", "平板预览", "桌面终端", "高像素比", "缩放核对", "矢量边缘", "文字块",
  "SVG 图形", "坐标网格", "指北针", "高程点", "航道线", "档案卡片", "研究组海报",
  "会前检查", "细节核对", "颜色校正", "缓存复用", "顺序一致"
];
const svgKinds = ["compass", "grid", "wave", "route", "marker", "badge", "bars", "stack"];

function svgMarkup(kind, color, accent, strokeWidth) {
  const head = `<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100" viewBox="0 0 100 100">`;
  const defs = `<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${accent}" stop-opacity="0.22"/><stop offset="1" stop-color="${color}" stop-opacity="0.10"/></linearGradient></defs>`;
  const strokeCommon = `stroke="${color}" stroke-width="${strokeWidth}" stroke-linecap="round" stroke-linejoin="round"`;
  const lineCommon = `${strokeCommon} fill="none"`;
  const shapes = {
    compass: `<circle cx="50" cy="50" r="42" fill="url(#g)" ${strokeCommon}/><circle cx="50" cy="50" r="31" stroke-opacity="0.45" ${lineCommon}/><polygon points="50,14 58,50 50,86 42,50" fill="${color}" fill-opacity="0.82" stroke="${color}" stroke-width="2"/><polygon points="50,14 58,50 50,50 42,50" fill="#ffffff" fill-opacity="0.72"/><circle cx="50" cy="50" r="4" fill="${accent}"/>`,
    grid: `<rect x="8" y="8" width="84" height="84" rx="5" fill="url(#g)" ${strokeCommon}/><path d="M25 8V92M42 8V92M59 8V92M76 8V92M8 25H92M8 42H92M8 59H92M8 76H92" stroke="${color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" fill="none" stroke-opacity="0.42"/><circle cx="25" cy="25" r="3.2" fill="${color}"/><circle cx="76" cy="59" r="3.2" fill="${accent}"/>`,
    wave: `<rect x="6" y="10" width="88" height="80" rx="12" fill="url(#g)" stroke="none"/><path d="M8 58C24 30 36 86 52 58S78 30 92 58" ${lineCommon}/><path d="M8 72C24 48 36 92 52 72S78 48 92 72" ${lineCommon} stroke-opacity="0.48"/><circle cx="52" cy="58" r="4" fill="${accent}"/>`,
    route: `<rect x="6" y="8" width="88" height="84" rx="12" fill="url(#g)" stroke="none"/><polyline points="14,78 34,52 52,64 70,38 88,20" ${lineCommon}/><circle cx="14" cy="78" r="5" fill="#ffffff" stroke="${color}" stroke-width="3"/><circle cx="34" cy="52" r="4" fill="${accent}"/><circle cx="52" cy="64" r="4" fill="${accent}"/><circle cx="70" cy="38" r="4" fill="${accent}"/><circle cx="88" cy="20" r="5" fill="${color}"/>`,
    marker: `<path d="M50 7C70 7 84 22 84 42C84 66 50 93 50 93C50 93 16 66 16 42C16 22 30 7 50 7Z" fill="url(#g)" ${strokeCommon}/><circle cx="50" cy="42" r="15" ${lineCommon}/><circle cx="50" cy="42" r="5" fill="${accent}"/>`,
    badge: `<rect x="10" y="18" width="80" height="64" rx="15" fill="url(#g)" ${strokeCommon}/><polygon points="50,28 56,43 72,44 60,54 64,70 50,62 36,70 40,54 28,44 44,43" fill="${accent}" fill-opacity="0.86" stroke="${color}" stroke-width="2"/>`,
    bars: `<rect x="8" y="10" width="84" height="80" rx="10" fill="url(#g)" stroke="none"/><rect x="15" y="55" width="11" height="29" rx="3" fill="${color}" fill-opacity="0.78"/><rect x="32" y="39" width="11" height="45" rx="3" fill="${accent}" fill-opacity="0.82"/><rect x="49" y="25" width="11" height="59" rx="3" fill="${color}" fill-opacity="0.9"/><rect x="66" y="45" width="11" height="39" rx="3" fill="${accent}" fill-opacity="0.72"/><rect x="83" y="33" width="9" height="51" rx="3" fill="${color}" fill-opacity="0.62"/><path d="M10 84H92" ${lineCommon} stroke-opacity="0.5"/>`,
    stack: `<rect x="12" y="18" width="58" height="58" rx="12" fill="${color}" fill-opacity="0.20" stroke="${color}" stroke-width="3"/><circle cx="58" cy="42" r="30" fill="${accent}" fill-opacity="0.28" stroke="${accent}" stroke-width="3"/><rect x="34" y="42" width="54" height="42" rx="10" fill="#ffffff" fill-opacity="0.82" stroke="${color}" stroke-width="3"/><path d="M44 63H78M44 54H70" ${lineCommon}/>`
  };
  return `${head}${defs}${shapes[kind] ?? shapes.grid}</svg>`;
}

function makeText(id, index, slot, tier, forcedTarget) {
  const rng = mulberry32(0x51a7 + index * 97 + tier.length * 13);
  const baseSize = tier === "base" ? 14 + Math.floor(rng() * 7) : 12 + Math.floor(rng() * 4);
  const label = textLabels[index % textLabels.length];
  const serial = String(index + 1).padStart(3, "0");
  const isSerif = index % 7 === 0;
  return {
    id,
    kind: "text",
    type: "text",
    role: forcedTarget?.role ?? (index % 11 === 0 ? "caption" : "label"),
    x: slot.x,
    y: slot.y,
    w: slot.w,
    h: slot.h,
    z: index + 10,
    text: {
      content: `${label} ${serial}`,
      fontFamily: isSerif ? "Noto Serif SC" : "Noto Sans SC",
      fontSize: baseSize,
      fontWeight: index % 5 === 0 ? 700 : 500,
      color: index % 9 === 0 ? "#0f4c81" : "#172033",
      lineHeight: 1.24,
      align: "left",
      maxLines: tier === "base" ? 3 : 2
    },
    ...(forcedTarget ? { usageTarget: forcedTarget } : {})
  };
}

function makeSvg(id, index, slot, tier, forcedTarget) {
  const rng = mulberry32(0x7e57 + index * 131 + tier.length * 17);
  const kind = svgKinds[index % svgKinds.length];
  const color = palette[index % palette.length];
  const accent = palette[(index + 3) % palette.length];
  const size = tier === "base" ? Math.min(slot.w, slot.h) - 8 : Math.min(slot.w, slot.h) - 4;
  const x = slot.x + (slot.w - size) / 2;
  const y = slot.y + (slot.h - size) / 2;
  const strokeWidth = tier === "base" ? 3.2 + rng() * 1.4 : 3.6 + rng() * 1.2;
  return {
    id,
    kind: "svg",
    type: "svg",
    role: forcedTarget?.role ?? "svg-fragment",
    x: Number(x.toFixed(2)),
    y: Number(y.toFixed(2)),
    w: size,
    h: size,
    z: index + 10,
    svg: {
      kind,
      color,
      accent,
      strokeWidth: Number(strokeWidth.toFixed(2)),
      markup: svgMarkup(kind, color, accent, Number(strokeWidth.toFixed(2)))
    },
    ...(forcedTarget ? { usageTarget: forcedTarget } : {})
  };
}

function generateTier(tierConfig) {
  const tier = tierConfig.id;
  const fragments = [];
  const targetBySlot = new Map();

  if (tier === "base") {
    fragments.push({
      id: "text-primary-007",
      kind: "text",
      type: "text",
      role: "title",
      x: 56,
      y: 42,
      w: 850,
      h: 76,
      z: 100,
      text: {
        content: "流域测绘海报协同编辑验收",
        fontFamily: "Noto Serif SC",
        fontSize: 40,
        fontWeight: 800,
        color: "#10243f",
        lineHeight: 1.18,
        align: "left",
        maxLines: 1
      }
    });
    fragments.push({
      id: "text-subtitle-001",
      kind: "text",
      type: "text",
      role: "subtitle",
      x: 60,
      y: 128,
      w: 790,
      h: 34,
      z: 99,
      text: {
        content: "平板与桌面 Chromium 真实渲染 · 绘制预算、交互预算与会话一致性联合裁定",
        fontFamily: "Noto Sans SC",
        fontSize: 19,
        fontWeight: 500,
        color: "#42526e",
        lineHeight: 1.25,
        align: "left",
        maxLines: 1
      }
    });
    fragments.push({
      id: "svg-stack-001",
      kind: "svg",
      type: "svg",
      role: "stack-svg",
      x: 1102,
      y: 34,
      w: 132,
      h: 132,
      z: 98,
      svg: {
        kind: "stack",
        color: "#0f4c81",
        accent: "#2a9d8f",
        strokeWidth: 4.2,
        markup: svgMarkup("stack", "#0f4c81", "#2a9d8f", 4.2)
      }
    });

    const forced = new Map([
      [14, { role: "text", ordinal: 15 }],
      [16, { role: "svg", ordinal: 3 }],
      [26, { role: "text", ordinal: 21 }],
      [28, { role: "svg", ordinal: 12 }],
      [38, { role: "primary-text", ordinal: 7 }],
      [40, { role: "stack-svg", ordinal: 1 }],
      [49, { role: "text", ordinal: 44 }],
      [61, { role: "svg", ordinal: 24 }]
    ]);
    targetBySlot.set(14, "text");
    targetBySlot.set(26, "text");
    targetBySlot.set(38, "text");
    targetBySlot.set(49, "text");
    targetBySlot.set(16, "svg");
    targetBySlot.set(28, "svg");
    targetBySlot.set(40, "svg");
    targetBySlot.set(61, "svg");

    const svgSlots = new Set([...targetBySlot.keys()].filter((slot) => targetBySlot.get(slot) === "svg"));
    const rng = mulberry32(125001);
    const candidates = Array.from({ length: 77 }, (_, index) => index)
      .filter((slot) => !targetBySlot.has(slot))
      .sort((a, b) => rng() - 0.5);
    for (const slot of candidates) {
      if (svgSlots.size >= 25) break;
      svgSlots.add(slot);
    }

    let textIndex = 0;
    let svgIndex = 0;
    for (let slotIndex = 0; slotIndex < 77; slotIndex += 1) {
      const column = slotIndex % 11;
      const row = Math.floor(slotIndex / 11);
      const slot = {
        x: 40 + column * 110,
        y: 190 + row * 97,
        w: 92,
        h: 72
      };
      const isSvg = svgSlots.has(slotIndex);
      const forcedTarget = forced.get(slotIndex);
      if (isSvg) {
        svgIndex += 1;
        fragments.push(makeSvg(`svg-base-${String(svgIndex).padStart(3, "0")}`, slotIndex + 3, slot, "base", forcedTarget));
      } else {
        textIndex += 1;
        fragments.push(makeText(`text-base-${String(textIndex).padStart(3, "0")}`, slotIndex + 3, slot, "base", forcedTarget));
      }
    }
  } else {
    const forced = new Map([
      [88, { role: "svg", ordinal: 3 }],
      [90, { role: "svg", ordinal: 12 }],
      [108, { role: "text", ordinal: 21 }],
      [109, { role: "primary-text", ordinal: 7 }],
      [110, { role: "stack-svg", ordinal: 1 }],
      [128, { role: "text", ordinal: 15 }],
      [129, { role: "text", ordinal: 44 }],
      [150, { role: "svg", ordinal: 24 }]
    ]);
    const svgSlots = new Set([88, 90, 110, 150]);
    const rng = mulberry32(125003);
    const candidates = Array.from({ length: 240 }, (_, index) => index)
      .filter((slot) => !forced.has(slot))
      .sort((a, b) => rng() - 0.5);
    for (const slot of candidates) {
      if (svgSlots.size >= 78) break;
      svgSlots.add(slot);
    }

    let textIndex = 0;
    let svgIndex = 0;
    for (let slotIndex = 0; slotIndex < 240; slotIndex += 1) {
      const column = slotIndex % 20;
      const row = Math.floor(slotIndex / 20);
      const slot = {
        x: 32 + column * 61 + 2,
        y: 180 + row * 60 + 4,
        w: 50,
        h: 46
      };
      const isSvg = svgSlots.has(slotIndex);
      const forcedTarget = forced.get(slotIndex);
      if (isSvg) {
        svgIndex += 1;
        fragments.push(makeSvg(`svg-triple-${String(svgIndex).padStart(3, "0")}`, slotIndex, slot, "triple", forcedTarget));
      } else {
        textIndex += 1;
        fragments.push(makeText(`text-triple-${String(textIndex).padStart(3, "0")}`, slotIndex, slot, "triple", forcedTarget));
      }
    }
  }

  fragments.sort((a, b) => a.z - b.z || a.id.localeCompare(b.id));
  const layerOrder = fragments.map((fragment) => fragment.id);
  const textCount = fragments.filter((fragment) => fragment.type === "text").length;
  const svgCount = fragments.filter((fragment) => fragment.type === "svg").length;
  if (fragments.length !== tierConfig.fragmentCount || textCount !== tierConfig.textCount || svgCount !== tierConfig.svgCount) {
    throw new Error(`Corpus ${tier} count mismatch: ${fragments.length}/${textCount}/${svgCount}, expected ${tierConfig.fragmentCount}/${tierConfig.textCount}/${tierConfig.svgCount}`);
  }
  return {
    schema: "poster-document/v1",
    tier,
    poster: { ...policy.render.posterWidth ? { width: policy.render.posterWidth, height: policy.render.posterHeight, background: "#f7f4ec" } : {} },
    fragments,
    layerOrder,
    sequenceId: sequence.sequenceId
  };
}

function applySequenceExpectation(document) {
  const fragmentsById = new Map(document.fragments.map((fragment) => [fragment.id, fragment]));
  const targetKey = (target) => `${target.role}:${target.ordinal}`;
  const targetsByKey = new Map();
  for (const fragment of document.fragments) {
    if (fragment.usageTarget) targetsByKey.set(targetKey(fragment.usageTarget), fragment);
  }
  const edits = [];
  for (const step of sequence.steps) {
    if (step.type === "drag") {
      const target = targetsByKey.get(`${step.targetRole}:${step.targetOrdinal}`);
      if (!target) throw new Error(`Missing sequence target ${step.targetRole}:${step.targetOrdinal} in ${document.tier}`);
      target.x = Number((target.x + step.dxCssAtZoomOne).toFixed(3));
      target.y = Number((target.y + step.dyCssAtZoomOne).toFixed(3));
      edits.push({ sequenceStep: step.label, fragmentId: target.id, x: target.x, y: target.y });
    }
    if (step.type === "layer-action") {
      const target = targetsByKey.get(`${step.targetRole}:${step.targetOrdinal}`);
      if (!target) throw new Error(`Missing layer target ${step.targetRole}:${step.targetOrdinal}`);
      const maxZ = Math.max(...document.fragments.map((fragment) => fragment.z));
      target.z = maxZ + 1000;
      edits.push({ sequenceStep: step.label, fragmentId: target.id, z: target.z });
    }
  }
  document.fragments.sort((a, b) => a.z - b.z || a.id.localeCompare(b.id));
  document.layerOrder = document.fragments.map((fragment) => fragment.id);
  return { edits, layerOrder: document.layerOrder, fragments: document.fragments.map((fragment) => ({ id: fragment.id, x: fragment.x, y: fragment.y, z: fragment.z, orderIndex: document.layerOrder.indexOf(fragment.id) })) };
}

const base = generateTier(policy.corpusTiers[0]);
const triple = generateTier(policy.corpusTiers[1]);
const corpus = {
  schema: "poster-corpus-bundle/v1",
  policyVersion: policy.policyVersion,
  sequenceId: sequence.sequenceId,
  generatedAt: "2026-12-10T00:00:00+08:00",
  policy,
  sequence,
  tiers: { base, triple }
};

const expectedBase = applySequenceExpectation(structuredClone(base));
const expectedTriple = applySequenceExpectation(structuredClone(triple));

mkdirSync(resolve(root, "corpus"), { recursive: true });
writeFileSync(resolve(root, "corpus/poster-corpus.json"), `${JSON.stringify(corpus, null, 2)}\n`, "utf8");
writeFileSync(resolve(root, "corpus/expected-edits.json"), `${JSON.stringify({
  policyVersion: policy.policyVersion,
  sequenceId: sequence.sequenceId,
  base: expectedBase,
  triple: expectedTriple
}, null, 2)}\n`, "utf8");
writeFileSync(resolve(root, "corpus/manifest.json"), `${JSON.stringify({
  policyVersion: policy.policyVersion,
  generatedAt: corpus.generatedAt,
  tiers: policy.corpusTiers,
  files: ["poster-corpus.json", "expected-edits.json", "manifest.json"]
}, null, 2)}\n`, "utf8");

console.log(`generated corpus: base=${base.fragments.length}, triple=${triple.fragments.length}; expected edits base=${expectedBase.edits.length}, triple=${expectedTriple.edits.length}`);
