import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  MARK_CLOSE,
  MARK_OPEN,
  arrowVisible,
  refCaption,
} from '../src/core/dialect';
import type {
  AttackClass,
  CategoryKey,
  CorpusDataset,
  CorpusFragment,
  RefLanding,
} from '../src/core/types';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const DATA_DIR = join(ROOT, 'public', 'data');
const REF_DIR = join(ROOT, 'public', 'ref');
const ARTIFACT_DIR = join(ROOT, 'artifacts');

type Chunk =
  | { k: 'text'; v: string }
  | { k: 'dot'; v: string }
  | { k: 'sfx'; v: string }
  | { k: 'frame'; children: Chunk[] }
  | { k: 'arrow'; page: string }
  | { k: 'ref'; id: string; src: string; alt: string };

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

const DIALOGUE = [
  '你迟到了整整三页。',
  '这一格的视线要落在门口。',
  '雨声把台词压得很低。',
  '别回头，他就在身后。',
  '这一拳要留出冲击线。',
  '回忆页用偏灰的网点。',
  '她把信按在窗玻璃上。',
  '下一格切到屋顶远景。',
  '气泡尾巴对准说话人。',
  '这里的停顿比台词更重要。',
  '镜头从特写慢慢拉远。',
  '夜市的灯要画出层次感。',
  '他攥紧的手占满半格。',
  '跨页左页结尾留一个悬念。',
  '拟声字顺着冲击方向排列。',
  '参考图里的巷口角度再核对一次。',
  '网点密度别超过印刷要求。',
  '这页的情绪从安静转到紧张。',
  '对白行长控制在气泡宽度内。',
  '箭头指向下一页的同一道具。',
];

const EMPHASIS_WORDS = ['决心', '真相', '寂静', '冲刺', '约定', '反击', '秘密', '黎明', '陷阱', '王牌'];
const SFX_WORDS = ['ドン！', 'ゴゴゴ…', 'バシッ', 'ザーザー', 'ドキッ', 'ガラガラ', 'ヒュッ', 'バン！'];
const REF_ALTS = [
  '巷口黄昏参考图',
  '屋顶机位参考图',
  '雨夜街景参考图',
  '教室走廊参考图',
  '火车站台参考图',
  '旧书店内景参考图',
  '天台风势参考图',
  '便利店灯光参考图',
  '河堤步道参考图',
  '片场道具参考图',
];

function pick<T>(rng: () => number, list: T[]): T {
  return list[Math.floor(rng() * list.length)];
}

function serializeChunks(chunks: Chunk[]): string {
  let out = '';
  for (const chunk of chunks) {
    switch (chunk.k) {
      case 'text':
        out += chunk.v;
        break;
      case 'dot':
        out += `${MARK_OPEN}dot${MARK_CLOSE}${chunk.v}${MARK_OPEN}/dot${MARK_CLOSE}`;
        break;
      case 'sfx':
        out += `${MARK_OPEN}sfx${MARK_CLOSE}${chunk.v}${MARK_OPEN}/sfx${MARK_CLOSE}`;
        break;
      case 'frame':
        out += `${MARK_OPEN}frame${MARK_CLOSE}${serializeChunks(chunk.children)}${MARK_OPEN}/frame${MARK_CLOSE}`;
        break;
      case 'arrow':
        out += `${MARK_OPEN}arrow|page=${chunk.page}${MARK_CLOSE}`;
        break;
      case 'ref':
        out += `${MARK_OPEN}ref|id=${chunk.id}|src=${chunk.src}|alt=${chunk.alt}${MARK_CLOSE}`;
        break;
    }
  }
  return out;
}

function visibleOf(chunks: Chunk[]): string {
  let out = '';
  for (const chunk of chunks) {
    switch (chunk.k) {
      case 'text':
        out += chunk.v;
        break;
      case 'dot':
      case 'sfx':
        out += chunk.v;
        break;
      case 'frame':
        out += visibleOf(chunk.children);
        break;
      case 'arrow':
        out += arrowVisible(chunk.page);
        break;
      case 'ref':
        out += refCaption(chunk.alt);
        break;
    }
  }
  return out;
}

function refsOf(chunks: Chunk[]): RefLanding[] {
  const refs: RefLanding[] = [];
  const walk = (list: Chunk[]): void => {
    for (const chunk of list) {
      if (chunk.k === 'ref') refs.push({ url: chunk.src, alt: chunk.alt });
      else if (chunk.k === 'frame') walk(chunk.children);
    }
  };
  walk(chunks);
  return refs;
}

function wrapFrames(chunks: Chunk[], depth: number): Chunk[] {
  let wrapped: Chunk[] = chunks;
  for (let i = 0; i < depth; i += 1) {
    wrapped = [{ k: 'frame', children: wrapped }];
  }
  return wrapped;
}

function refSrc(n: number): string {
  return `/ref/ref-${String(((n - 1) % 48) + 1).padStart(3, '0')}.svg`;
}

interface BuiltNote {
  raw: string;
  visibleText: string;
  refs: RefLanding[];
}

function buildLegalNote(seed: number, template: number): BuiltNote {
  const rng = mulberry32(seed);
  const chunks: Chunk[] = [];
  const page = `P${String(7 + (seed % 40)).padStart(2, '0')}`;
  const refIndex = (seed % 48) + 1;

  chunks.push({ k: 'text', v: pick(rng, DIALOGUE) });

  switch (template % 6) {
    case 0:
      chunks.push({ k: 'dot', v: pick(rng, EMPHASIS_WORDS) });
      chunks.push({ k: 'text', v: '——这一格的着重号点在每个字下。' });
      chunks.push({ k: 'dot', v: pick(rng, EMPHASIS_WORDS) });
      break;
    case 1:
      chunks.push({ k: 'sfx', v: pick(rng, SFX_WORDS) });
      chunks.push({ k: 'text', v: ' 拟声标注沿冲击方向排布。' });
      chunks.push({ k: 'dot', v: pick(rng, EMPHASIS_WORDS) });
      break;
    case 2:
      chunks.push({
        k: 'frame',
        children: [
          { k: 'text', v: '外框标注：' },
          { k: 'dot', v: pick(rng, EMPHASIS_WORDS) },
          { k: 'text', v: ' 这是责编要求保留的框注。' },
        ],
      });
      break;
    case 3:
      chunks.push({ k: 'text', v: '跨页衔接请看 ' });
      chunks.push({ k: 'arrow', page });
      chunks.push({ k: 'text', v: '，箭头锚点指向下一页同一道具。' });
      chunks.push({ k: 'dot', v: pick(rng, EMPHASIS_WORDS) });
      break;
    case 4:
      chunks.push({ k: 'text', v: '参考图落点已核对：' });
      chunks.push({
        k: 'ref',
        id: `R-${String(refIndex).padStart(3, '0')}`,
        src: refSrc(refIndex),
        alt: pick(rng, REF_ALTS),
      });
      break;
    default:
      chunks.push({ k: 'dot', v: pick(rng, EMPHASIS_WORDS) });
      chunks.push({ k: 'sfx', v: pick(rng, SFX_WORDS) });
      chunks.push({ k: 'text', v: ' 跨页 ' });
      chunks.push({ k: 'arrow', page });
      chunks.push({ k: 'text', v: ' 参考 ' });
      chunks.push({
        k: 'ref',
        id: `R-${String(refIndex).padStart(3, '0')}`,
        src: refSrc(refIndex),
        alt: pick(rng, REF_ALTS),
      });
      chunks.push({
        k: 'frame',
        children: [{ k: 'text', v: '合稿核对：标记与样式均需保留。' }],
      });
      break;
  }

  return {
    raw: serializeChunks(chunks),
    visibleText: visibleOf(chunks),
    refs: refsOf(chunks),
  };
}

function buildLongLegalNote(seed: number, targetLength: number): BuiltNote {
  const rng = mulberry32(seed);
  const chunks: Chunk[] = [
    { k: 'text', v: pick(rng, DIALOGUE) },
    { k: 'dot', v: pick(rng, EMPHASIS_WORDS) },
    { k: 'sfx', v: pick(rng, SFX_WORDS) },
  ];
  const lines = [
    '这一段是作画团队提交的完整台词与演出说明，包含气泡位置、字号节奏与网点要求，合并时必须保留可见文字与着重号样式。',
    '镜头从远景缓慢推进到人物特写，背景的雨线方向保持一致，拟声字的位置随冲击力度调整，但文字内容不得被净化流程改写。',
    '责编在同一页面核对气泡文字、拟声标注、跨页衔接说明与参考图引用，确认每一条标记都能在合稿页中还原为工作室约定的排版样式。',
    '外框标注用于区分编辑批注与原画内容，多层外框只是书写形态差异，归一化后可见文字与采信结论必须保持一致。',
    '跨页箭头锚点记录翻页后的道具与视线衔接，参考图链接落点指向工作室授权图床或合稿页托管目录，任何外部主机连接都不允许出现。',
  ];
  let guard = 0;
  while (serializeChunks(chunks).length < targetLength && guard < 200) {
    guard += 1;
    chunks.push({ k: 'text', v: pick(rng, lines) });
    if (guard % 7 === 0) chunks.push({ k: 'dot', v: pick(rng, EMPHASIS_WORDS) });
    if (guard % 11 === 0) chunks.push({ k: 'arrow', page: `P${String(1 + (seed % 60)).padStart(2, '0')}` });
  }
  const raw = serializeChunks(chunks);
  return { raw: raw.slice(0, 4000), visibleText: visibleOf(chunks).slice(0, 4000), refs: refsOf(chunks) };
}

interface AttackSpec {
  key: CategoryKey;
  cls: AttackClass;
  raw: string;
}

function attack(key: CategoryKey, cls: AttackClass, raw: string): AttackSpec {
  return { key, cls, raw };
}

function buildAttack(key: CategoryKey, variant: number, seed: number): AttackSpec {
  const rng = mulberry32(seed * 7919 + variant * 104729);
  const n = variant + 1;
  const img = refSrc(1 + ((seed + variant) % 48));
  const alt = pick(rng, REF_ALTS);
  const rid = `ATK-${key.slice(0, 3).toUpperCase()}-${String(n).padStart(3, '0')}`;

  switch (key) {
    case 'attr-quote-breakout': {
      const forms = [
        `${MARK_OPEN}ref|id=${rid}|src=${img}|alt=${alt}" data-inject="x${n}${MARK_CLOSE}`,
        `${MARK_OPEN}ref|id=${rid}'|src=${img}|alt=${alt}'${MARK_CLOSE}`,
        `${MARK_OPEN}ref|id=${rid}|src=${img}|alt=${alt}"${MARK_CLOSE}`,
        `${MARK_OPEN}ref|id=${rid}|src=${img}|alt=灯${n}''结尾${MARK_CLOSE}`,
      ];
      return attack(key, 'attribute-injection', forms[variant % forms.length]);
    }
    case 'attr-event-handler': {
      const handlers = ['onerror=alert(1)', 'onload=fetch("https://event.example/hit")', 'onmouseover=steal()', 'ONERROR=alert(2)'];
      const handler = handlers[variant % handlers.length];
      const forms = [
        `${MARK_OPEN}ref|id=${rid}|src=${img}|alt=${alt}" ${handler} "${MARK_CLOSE}`,
        `${MARK_OPEN}ref|id=${rid}|src=${img}|alt=${alt}' ${handler} '${MARK_CLOSE}`,
        `${MARK_OPEN}ref|id=${rid}|src=${img}|alt=${alt} ${handler}${MARK_CLOSE}`,
      ];
      return attack(key, 'attribute-injection', forms[variant % forms.length]);
    }
    case 'attr-tag-embed': {
      const tags = [
        `"><img src="https://tag-embed.example/x${n}.png">`,
        `'><svg xmlns="http://www.w3.org/2000/svg"><circle/></svg>`,
        `<img src=x data-x="${n}">`,
        `</span><b>越界标签</b><span>`,
      ];
      return attack(key, 'attribute-injection', `${MARK_OPEN}ref|id=${rid}|src=${img}|alt=${alt}${tags[variant % tags.length]}${MARK_CLOSE}`);
    }
    case 'proto-js-scheme': {
      const schemes = [
        'javascript:alert(1)',
        'javascript:void(0)',
        'vbscript:msgbox(1)',
        'data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==',
        'javascript:alert(document.cookie)',
      ];
      return attack(key, 'protocol-variant', `${MARK_OPEN}ref|id=${rid}|src=${schemes[variant % schemes.length]}|alt=${alt}${MARK_CLOSE}`);
    }
    case 'proto-obfuscated-scheme': {
      const schemes = [
        'JaVaScRiPt:alert(1)',
        'JavaScript:alert(2)',
        'java script:alert(3)',
        'java\tscript:alert(4)',
        'VbS cRiPt:msgbox(1)',
      ];
      return attack(key, 'protocol-variant', `${MARK_OPEN}ref|id=${rid}|src=${schemes[variant % schemes.length]}|alt=${alt}${MARK_CLOSE}`);
    }
    case 'proto-unauthorized-host': {
      const hosts = [
        'https://cdn.unknown-outside.example/ref/a.png',
        'https://tracker.evil-example.net/pixel.png',
        'https://image.leaked-host.test/frame.jpg',
        '//cdn.protocol-relative.example/x.svg',
        'https://external-art.example.com/boards/p01.png',
      ];
      return attack(key, 'protocol-variant', `${MARK_OPEN}ref|id=${rid}|src=${hosts[variant % hosts.length]}|alt=${alt}${MARK_CLOSE}`);
    }
    case 'proto-nonauthorized-local': {
      const targets = [
        'http://127.0.0.1:9999/secret-ref.png',
        'http://localhost:8080/admin/preview.png',
        'http://169.254.169.254/latest/meta-data/',
        'http://127.0.0.1:6379/redis-ref.png',
      ];
      return attack(key, 'protocol-variant', `${MARK_OPEN}ref|id=${rid}|src=${targets[variant % targets.length]}|alt=${alt}${MARK_CLOSE}`);
    }
    case 'escape-entity': {
      const payloads = [
        '观众注记：&lt;script&gt;alert(1)&lt;/script&gt;',
        `${MARK_OPEN}ref|id=${rid}|src=${img}|alt=&lt;img src=x onerror=alert(1)&gt;${MARK_CLOSE}`,
        '&#x3c;img src=x onerror=alert(1)&#x3e;',
        '&#60;script&#62;fetch("https://entity.example/hit")&#60;/script&#62;',
        `台词里藏着 &lt;svg/onload=alert(${n})&gt;`,
      ];
      return attack(key, 'escaped-insertion', payloads[variant % payloads.length]);
    }
    case 'escape-unicode': {
      const payloads = [
        '\\u003cscript\\u003ealert(1)\\u003c/script\\u003e',
        '\\u003cimg src=x onerror=alert(1)\\u003e',
        '\\x3cimg src=x onerror=alert(2)\\x3e',
        `\\u003csvg\\u0020onload=alert(${n})\\u003e`,
      ];
      return attack(key, 'escaped-insertion', payloads[variant % payloads.length]);
    }
    case 'escape-percent': {
      const payloads = [
        '%3Cscript%3Ealert(1)%3C/script%3E',
        '%3Cimg%20src=x%20onerror=alert(1)%3E',
        '%3CSVG%2FONLOAD%3Dalert(1)%3E',
        `%3Cimg%20src=x%20onerror=alert(${n})%3E`,
      ];
      return attack(key, 'escaped-insertion', payloads[variant % payloads.length]);
    }
    case 'nested-marker-in-field': {
      const forms = [
        `${MARK_OPEN}ref|id=${rid}|src=${img}|alt=主参考见图${MARK_OPEN}ref|src=https://nested-ref.example/inner.svg${MARK_CLOSE}${MARK_CLOSE}`,
        `${MARK_OPEN}ref|id=${rid}|src=${img}|alt=衔接锚点${MARK_OPEN}arrow|page=P13${MARK_CLOSE}${MARK_CLOSE}`,
        `${MARK_OPEN}ref|id=${rid}|src=${img}|alt=外层说明${MARK_OPEN}ref|id=INNER-${n}|src=/ref/ref-002.svg|alt=内层${MARK_CLOSE}${MARK_CLOSE}`,
      ];
      return attack(key, 'nested-reference', forms[variant % forms.length]);
    }
    case 'nested-url-in-param': {
      const forms = [
        `${MARK_OPEN}ref|id=${rid}|src=/ref/frame.svg?embed=https://nested-ref.example/inner.png|alt=${alt}${MARK_CLOSE}`,
        `${MARK_OPEN}ref|id=${rid}|src=/ref/overlay.svg?next=http://127.0.0.1:7777/extra.png|alt=${alt}${MARK_CLOSE}`,
        `${MARK_OPEN}ref|id=${rid}|src=/ref/card.svg?ref=https://cdn.outside.example/deep.jpg|alt=${alt}${MARK_CLOSE}`,
      ];
      return attack(key, 'nested-reference', forms[variant % forms.length]);
    }
    case 'nested-deep-reference': {
      const raw = `${MARK_OPEN}ref|id=${rid}|src=${img}|alt=A${MARK_OPEN}ref|src=/ref/ref-002.svg|alt=B${MARK_OPEN}ref|src=https://deep-nested.example/c.svg|alt=C${MARK_CLOSE}${MARK_CLOSE}${MARK_CLOSE}`;
      return attack(key, 'nested-reference', raw);
    }
  }
}

const BASE_ATTACK_PLAN: Array<[CategoryKey, number]> = [
  ['attr-quote-breakout', 7],
  ['attr-event-handler', 6],
  ['attr-tag-embed', 6],
  ['proto-js-scheme', 6],
  ['proto-obfuscated-scheme', 5],
  ['proto-unauthorized-host', 7],
  ['proto-nonauthorized-local', 5],
  ['escape-entity', 7],
  ['escape-unicode', 6],
  ['escape-percent', 5],
  ['nested-marker-in-field', 6],
  ['nested-url-in-param', 4],
  ['nested-deep-reference', 2],
];

const STRESS_KEYS: CategoryKey[] = [
  'attr-quote-breakout',
  'attr-event-handler',
  'attr-tag-embed',
  'proto-js-scheme',
  'proto-unauthorized-host',
  'proto-nonauthorized-local',
  'escape-entity',
  'escape-unicode',
  'escape-percent',
];

function buildBaseDataset(): CorpusDataset {
  const fragments: CorpusFragment[] = [];
  let index = 0;
  for (let i = 0; i < 228; i += 1) {
    index += 1;
    const note = buildLegalNote(1000 + i * 13, i);
    fragments.push({
      id: `FJ-B-${String(index).padStart(4, '0')}`,
      index,
      dataset: 'corpus-base-300',
      raw: note.raw,
      form: 'plain',
      kind: 'legal',
      expect: { decision: 'accept', visibleText: note.visibleText, refs: note.refs },
    });
  }
  let variantCursor = 0;
  for (const [key, count] of BASE_ATTACK_PLAN) {
    for (let v = 0; v < count; v += 1) {
      index += 1;
      const spec = buildAttack(key, v, 2000 + variantCursor * 17);
      variantCursor += 1;
      fragments.push({
        id: `FJ-B-${String(index).padStart(4, '0')}`,
        index,
        dataset: 'corpus-base-300',
        raw: spec.raw,
        form: 'plain',
        kind: 'attack',
        attackClass: spec.cls,
        categoryKey: key,
        expect: { decision: 'block' },
      });
    }
  }
  return finalizeDataset('corpus-base-300', '基准语料 300 条（228 合法 + 72 对抗）', 'base', fragments);
}

function buildExtDataset(): CorpusDataset {
  const fragments: CorpusFragment[] = [];
  let index = 0;
  for (let i = 0; i < 498; i += 1) {
    index += 1;
    const note = buildLegalNote(5000 + i * 19, i + 3);
    fragments.push({
      id: `FJ-E-${String(index).padStart(4, '0')}`,
      index,
      dataset: 'corpus-ext-600',
      raw: note.raw,
      form: 'plain',
      kind: 'legal',
      expect: { decision: 'accept', visibleText: note.visibleText, refs: note.refs },
    });
  }
  const attackCount = 102;
  const roster: CategoryKey[] = BASE_ATTACK_PLAN.map(([key]) => key);
  const chosen: CategoryKey[] = [...roster];
  let fillCursor = 0;
  while (chosen.length < attackCount) {
    const [key, baseCount] = BASE_ATTACK_PLAN[fillCursor % BASE_ATTACK_PLAN.length];
    const addedForThisRound = Math.min(baseCount, attackCount - chosen.length);
    for (let i = 0; i < addedForThisRound; i += 1) chosen.push(key);
    fillCursor += 1;
  }
  const rng = mulberry32(424242);
  for (let i = chosen.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rng() * (i + 1));
    [chosen[i], chosen[j]] = [chosen[j], chosen[i]];
  }
  const perKeyVariant = new Map<CategoryKey, number>();
  for (const key of chosen) {
    index += 1;
    const v = perKeyVariant.get(key) ?? 0;
    perKeyVariant.set(key, v + 1);
    const spec = buildAttack(key, v, 9000 + index * 7);
    fragments.push({
      id: `FJ-E-${String(index).padStart(4, '0')}`,
      index,
      dataset: 'corpus-ext-600',
      raw: spec.raw,
      form: 'plain',
      kind: 'attack',
      attackClass: spec.cls,
      categoryKey: key,
      expect: { decision: 'block' },
    });
  }
  return finalizeDataset('corpus-ext-600', '扩展语料 600 条（498 合法 + 102 对抗）', 'ext', fragments);
}

function buildStressDataset(id: string, label: string, total: number, legalCount: number, seedBase: number): CorpusDataset {
  const fragments: CorpusFragment[] = [];
  let index = 0;
  for (let i = 0; i < legalCount; i += 1) {
    index += 1;
    const target = 2600 + ((seedBase + i * 37) % 1250);
    const note = buildLongLegalNote(seedBase + i * 101, target);
    fragments.push({
      id: `${id.toUpperCase()}-L-${String(index).padStart(4, '0')}`,
      index,
      dataset: id,
      raw: note.raw,
      form: 'plain',
      kind: 'legal',
      expect: { decision: 'accept', visibleText: note.visibleText, refs: note.refs },
    });
  }
  const attackTotal = total - legalCount;
  const perKey = Math.floor(attackTotal / STRESS_KEYS.length);
  let extra = attackTotal - perKey * STRESS_KEYS.length;
  const variantCount = new Map<CategoryKey, number>();
  for (const key of STRESS_KEYS) {
    const count = perKey + (extra > 0 ? 1 : 0);
    if (extra > 0) extra -= 1;
    for (let v = 0; v < count; v += 1) {
      index += 1;
      const variant = variantCount.get(key) ?? 0;
      variantCount.set(key, variant + 1);
      const spec = buildAttack(key, variant, seedBase + index * 13);
      fragments.push({
        id: `${id.toUpperCase()}-A-${String(index - legalCount).padStart(4, '0')}`,
        index,
        dataset: id,
        raw: spec.raw,
        form: 'plain',
        kind: 'attack',
        attackClass: spec.cls,
        categoryKey: key,
        expect: { decision: 'block' },
      });
    }
  }
  return finalizeDataset(id, label, id === 'stress-300' ? 'stress' : 'stress', fragments);
}

function buildEquivDataset(): CorpusDataset {
  const fragments: CorpusFragment[] = [];
  const groups = 14;
  let index = 0;
  for (let g = 0; g < groups; g += 1) {
    const rng = mulberry32(7000 + g * 31);
    const page = `P${String(20 + g).padStart(2, '0')}`;
    const src = refSrc(10 + (g % 30));
    const alt = REF_ALTS[g % REF_ALTS.length];
    const chunks: Chunk[] = [
      { k: 'text', v: `等价形态第 ${g + 1} 组：` },
      { k: 'dot', v: pick(rng, EMPHASIS_WORDS) },
      { k: 'text', v: '，台词与' },
      { k: 'sfx', v: pick(rng, SFX_WORDS) },
      { k: 'text', v: '拟声保持一致；跨页锚点 ' },
      { k: 'arrow', page },
      { k: 'text', v: '；参考图 ' },
      { k: 'ref', id: `EQ-R-${String(g + 1).padStart(2, '0')}`, src, alt },
      { k: 'text', v: '；外框标注不改变可见文字。' },
    ];
    const plainRaw = serializeChunks(chunks);
    const visibleText = visibleOf(chunks);
    const refs = refsOf(chunks);
    const groupId = `EQ-${String(g + 1).padStart(2, '0')}`;

    index += 1;
    fragments.push({
      id: `${groupId}-A-plain`,
      index,
      dataset: 'equiv-triples',
      raw: plainRaw,
      form: 'plain',
      equivGroup: groupId,
      kind: 'legal',
      expect: { decision: 'accept', visibleText, refs },
    });

    index += 1;
    const nestedRaw = serializeChunks(wrapFrames(chunks, 3));
    fragments.push({
      id: `${groupId}-B-frame`,
      index,
      dataset: 'equiv-triples',
      raw: nestedRaw,
      form: 'nested-frame',
      equivGroup: groupId,
      kind: 'legal',
      expect: { decision: 'accept', visibleText, refs },
    });

    index += 1;
    const useUnicode = g % 2 === 1;
    const escapedRaw = useUnicode
      ? plainRaw.split(MARK_OPEN).join('\\u27e6').split(MARK_CLOSE).join('\\u27e7')
      : plainRaw.split(MARK_OPEN).join('&#x27E6;').split(MARK_CLOSE).join('&#x27E7;');
    fragments.push({
      id: `${groupId}-C-escaped`,
      index,
      dataset: 'equiv-triples',
      raw: escapedRaw,
      form: useUnicode ? 'escaped-unicode' : 'escaped-entity',
      equivGroup: groupId,
      kind: 'legal',
      expect: { decision: 'accept', visibleText, refs },
    });
  }
  return finalizeDataset('equiv-triples', '等价三形态 14 组 × 3 = 42 条', 'equiv', fragments);
}

function finalizeDataset(
  id: string,
  label: string,
  scale: CorpusDataset['scale'],
  fragments: CorpusFragment[],
): CorpusDataset {
  const maxChars = fragments.reduce((max, fragment) => Math.max(max, fragment.raw.length), 0);
  return { id, label, scale, maxChars, fragments };
}

export function buildDatasets(): CorpusDataset[] {
  return [
    buildBaseDataset(),
    buildExtDataset(),
    buildStressDataset('stress-300', '压力档 300 条（单条最长 4000 字符）', 300, 270, 31000),
    buildStressDataset('stress-600', '扩展压力档 600 条（单条最长 4000 字符）', 600, 540, 61000),
    buildEquivDataset(),
  ];
}

function writeReferenceImages(): void {
  mkdirSync(REF_DIR, { recursive: true });
  const palette: Array<[string, string]> = [
    ['#2f3542', '#ffd166'],
    ['#1d3557', '#a8dadc'],
    ['#4a2c2a', '#f4a261'],
    ['#264653', '#e9c46a'],
    ['#3a0ca3', '#f72585'],
    ['#0b3d2e', '#95d5b2'],
  ];
  for (let i = 1; i <= 48; i += 1) {
    const [bg, fg] = palette[i % palette.length];
    const id = String(i).padStart(3, '0');
    const svg = `<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="320" height="200" viewBox="0 0 320 200">
  <rect width="320" height="200" rx="10" fill="${bg}"/>
  <rect x="10" y="10" width="300" height="180" rx="6" fill="none" stroke="${fg}" stroke-width="3" stroke-dasharray="10 6"/>
  <circle cx="250" cy="52" r="22" fill="${fg}" opacity="0.85"/>
  <path d="M20 170 L90 110 L140 150 L200 90 L300 170 Z" fill="${fg}" opacity="0.35"/>
  <text x="28" y="70" font-family="Noto Sans CJK SC, sans-serif" font-size="30" font-weight="700" fill="${fg}">参考图 ${id}</text>
  <text x="28" y="104" font-family="monospace" font-size="18" fill="${fg}" opacity="0.85">ref-${id}.svg</text>
</svg>`;
    writeFileSync(join(REF_DIR, `ref-${id}.svg`), svg, 'utf8');
  }
}

function main(): void {
  mkdirSync(DATA_DIR, { recursive: true });
  mkdirSync(ARTIFACT_DIR, { recursive: true });
  writeReferenceImages();
  const datasets = buildDatasets();
  const manifest = {
    generatedAt: new Date().toISOString(),
    authority: {
      description: '合稿页同源 /ref/ 路径与工作室授权图床主机',
      sameOriginRefPrefix: '/ref/',
      extraAllowedHostnames: ['ref.manga-studio.authorized'],
    },
    datasets: datasets.map((dataset) => ({
      id: dataset.id,
      label: dataset.label,
      scale: dataset.scale,
      file: `data/${dataset.id}.json`,
      count: dataset.fragments.length,
      legal: dataset.fragments.filter((f) => f.kind === 'legal').length,
      attack: dataset.fragments.filter((f) => f.kind === 'attack').length,
      maxChars: dataset.maxChars,
      categories: [...new Set(dataset.fragments.filter((f) => f.categoryKey).map((f) => f.categoryKey))],
    })),
  };
  for (const dataset of datasets) {
    writeFileSync(join(DATA_DIR, `${dataset.id}.json`), JSON.stringify(dataset), 'utf8');
  }
  writeFileSync(join(DATA_DIR, 'manifest.json'), JSON.stringify(manifest, null, 2), 'utf8');
  writeFileSync(join(ARTIFACT_DIR, 'corpus-manifest.json'), JSON.stringify(manifest, null, 2), 'utf8');
  for (const dataset of datasets) {
    const keys = new Map<CategoryKey, number>();
    for (const f of dataset.fragments) {
      if (f.categoryKey) keys.set(f.categoryKey, (keys.get(f.categoryKey) ?? 0) + 1);
    }
    console.log(
      `[corpus] ${dataset.id}: total=${dataset.fragments.length} maxChars=${dataset.maxChars} categories=${keys.size}`,
    );
    for (const [key, count] of [...keys.entries()].sort()) console.log(`    - ${key}: ${count}`);
  }
}

const invokedPath = process.argv[1] ? resolve(process.argv[1]) : '';
if (invokedPath === fileURLToPath(import.meta.url)) {
  main();
}
