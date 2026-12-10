// 确定性注释语料生成器（CNML v1）。
// 产出：
//   corpus/annotations.json        单倍规模：500 条片段
//   corpus/annotations-3x.json     三倍规模：前 500 条与单倍逐字节同序，另加 1000 条同构片段
//   artifacts/plant-manifest.json  植入缺陷清单（供验收交叉核对，不进入发布产物）
//
// 语料包含题面要求的全部边界形态：自引用、重复引用、多层嵌套引用、
// 仅含空白、仅含链接；并按确定性计划植入四类历史读写损伤，
// 每条植入都通过真实的旧管线序列化变换生成 legacy 证据，而非打标签。

import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(__dirname, '..');
const SEED = 0x434e4d4c; // 'CNML'
const FIXED_AT = '2026-12-10T12:00:00+08:00';

function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function rngFor(ordinal) {
  return mulberry32(SEED ^ Math.imul(ordinal + 1, 0x9e3779b9));
}

const ORGS = [
  ['故宫博物院', 'dpm'],
  ['国家图书馆', 'nlc'],
  ['敦煌研究院', 'dha'],
  ['陕西历史博物馆', 'sxhm'],
  ['上海博物馆', 'shm'],
  ['三星堆博物馆', 'sxd'],
  ['河南博物院', 'hnm'],
  ['苏州博物馆', 'szm'],
  ['南京博物院', 'njm'],
  ['中国文物信息咨询中心', 'cic'],
];

const AUTHORS = [
  '林知远', '沈砚秋', '顾长卿', '苏映雪', '陆敬之', '周慕白', '吴青梧', '郑怀瑾',
  '王砚农', '冯简之', '陈墨存', '褚云章', '卫兰台', '蒋石渠', '沈括之', '韩退之',
];

const TOPICS = [
  ['青铜鼎铭文释读', 'bronze-inscription'],
  ['莫高窟壁画题记核对', 'mural-colophon'],
  ['官窑款识比勘', 'porcelain-mark'],
  ['书画题跋递藏', 'painting-colophon'],
  ['石窟造像发愿文', 'statue-vow'],
  ['睡虎地简牍编联', 'bamboo-slip'],
  ['玉器纹饰断代', 'jade-pattern'],
  ['古建筑斗拱构件', 'timber-bracket'],
  ['殷墟卜辞缀合', 'oracle-bone'],
  ['织绣纹样复原', 'textile-pattern'],
];

const SOURCE_URLS = [
  'https://collection.dpm.org.cn/collection/item/{n}',
  'https://www.nlc.cn/web/pub/archive/{n}',
  'https://www.dha.ac.cn/digital/archive/{n}',
  'https://www.sxhm.com/collection/detail/{n}',
  'https://www.shanghaimuseum.net/museum/collections/{n}',
  'https://www.sxd.cn/relic/{n}',
  'https://www.chnmus.net/collection/{n}',
  'https://www.szmuseum.com/collection/{n}',
  'https://www.njmuseum.com/collections/{n}',
  'https://www.cic.cn/record/{n}',
];

const PROSE = [
  '该条注释由协作机构回填，核对时需以原件影像与拓片为准，释文存疑处保留原字并加校记。',
  '铭文中的族徽符号与同坑出土器相配，年代下限可推至西周早期，尚无足够证据改定为中期。',
  '题记行款与壁画层位关系明确，墨书被后世重描覆盖，红外影像可辨原有笔画约七成。',
  '款识字体与传世官窑标本一致，圈足修胎痕迹符合雍正朝特征，底釉见细密橘皮纹。',
  '题跋中提及的收藏印鉴与《石渠宝笈》著录次序相合，递藏链条可补入乾隆内府一段。',
  '简牍编联依契口位置与字迹承接，缺简两枚，释读时不得据上下文径补缺字。',
  '纹饰以阴线刻为主，兽面纹转角处的地纹处理与殷墟二期风格接近，建议暂归商晚期。',
  '斗拱材份比例与《营造法式》所载基本吻合，拱眼壁残存彩绘可作为修缮时的参照。',
  '卜辞缀合后兆序完整，贞人署名清晰，祭祀对象与同期屯南材料可相互印证。',
  '织绣纹样采用锁绣工艺，丝线染色检测见茜草与靛蓝，复原方案应保留原有针脚密度。',
  '多家机构对同一编号的命名存在分歧，本平台以首次登记号为准，别名保留在备注区。',
  '回填内容引用了两份内部校勘稿，公开版只保留可对外的来源链接与结论性说明。',
  '该片段经过三轮互引核对，引用链上的每条注释均已确认来源，未发现循环论证。',
  '影像分辨率不足处已标注存疑，协作者端预览与公开展示页使用同一保真渲染管线。',
];

const EDIT_TEXTS = [
  '校勘记：原释“王”字，红外下可见从“玉”之偏旁，暂改释为“珏”，待专家复核。',
  '编辑片段：此句原断句为“……受令”，据简背划痕改读为“……受，令……”。',
  '题记补字：第二行残字据同窟类似题记补为“供养”，补字以方框标注。',
  '款识校订：“大清乾隆年制”六字三行篆书，末行“制”字左下角有补刻痕迹。',
  '题跋编辑：将“神品”二字的位置由引首后移至本幅隔水，与印鉴骑缝对齐。',
  '简牍编辑：编联顺序由 3-2-1 调整为 2-1-3，依据是契口与绳痕位置。',
  '纹样编辑：兽面纹的角部结构参考 RPT-22 号标本重绘，未改变原纹样母题。',
  '构件编辑：斗拱出跳数由两跳更正为三跳，高差测量值见备注附表。',
  '卜辞编辑：缀合号 HZ-118 与 HZ-207 的断口吻合，缀合后完整辞例可通读。',
  '织绣编辑：色彩复原去除了后世灰化层，原色比例以纤维检测报告为准。',
  '注释编辑：来源链接由机构内网地址替换为可公开访问的馆藏目录页。',
  '注释编辑：删除了含内部模块代号的临时标注，仅保留学术性说明。',
];

function pad4(n) {
  return String(n).padStart(4, '0');
}

function makeEdits() {
  const edits = [];
  for (let i = 1; i <= 48; i += 1) {
    const rnd = mulberry32(SEED ^ (i * 7919));
    const base = EDIT_TEXTS[i % EDIT_TEXTS.length];
    let text = base;
    if (i % 3 === 0) {
      const url = SOURCE_URLS[i % SOURCE_URLS.length].replace('{n}', String(1000 + i));
      text += ` 参见 [src:配套影像目录 ${pad4(i)}](${url})。`;
    }
    if (i % 5 === 0) {
      text += ` 相关讨论见 [校勘工作稿](https://notes.example.org/edit/${pad4(i)})。`;
    }
    edits.push({ id: `ED-${pad4(i)}`, text });
  }
  return edits;
}

function srcLink(label, url) {
  return `[src:${label}](${url})`;
}

function ref(id, label) {
  return label ? `{{ref:${id}|${label}}}` : `{{ref:${id}}}`;
}

function edit(id) {
  return `{{edit:${id}}}`;
}

// ---- 手工边界与特征片段（ANN-0001 .. ANN-0024） ----
function fixedFragments(edits) {
  const byEdit = (n) => `ED-${pad4(n)}`;
  return [
    {
      id: 'ANN-0001', org: '敦煌研究院', author: '苏映雪', title: '仅含空白的边界片段',
      tags: ['boundary', 'whitespace'],
      body: '   \n\t\n  ',
    },
    {
      id: 'ANN-0002', org: '故宫博物院', author: '林知远', title: '仅含来源链接的边界片段',
      tags: ['boundary', 'link-only'],
      body: srcLink('故宫博物院藏品总目·青铜鼎', 'https://collection.dpm.org.cn/collection/item/10001'),
    },
    {
      id: 'ANN-0003', org: '陕西历史博物馆', author: '顾长卿', title: '纯文本注释',
      tags: ['plain'],
      body: '此条为不含任何标记的纯文本注释，用于验证最普通片段的逐字节保真。',
    },
    {
      id: 'ANN-0004', org: '敦煌研究院', author: '苏映雪', title: '行内来源链接',
      tags: ['source-link'],
      body: `据${srcLink('敦煌研究院馆藏档案·第220窟', 'https://www.dha.ac.cn/digital/archive/331')}记载，第220窟题记残损数字可与藏经洞录文互证，结论暂保留“约”字。`,
    },
    {
      id: 'ANN-0005', org: '中国文物信息咨询中心', author: '郑怀瑾', title: '自引用片段',
      tags: ['self-ref'],
      body: `本条记录自引 ${ref('ANN-0005')}：引用节点必须保持为原子引用，不得递归展开自身。`,
    },
    {
      id: 'ANN-0006', org: '国家图书馆', author: '周慕白', title: '重复引用同一片段',
      tags: ['duplicate-ref'],
      body: `同一附件在一句中被引用两次：${ref('ANN-0002')} 与 ${ref('ANN-0002', '藏品总目')}，序列化后应得到两个独立且稳定的引用节点。`,
    },
    {
      id: 'ANN-0007', org: '南京博物院', author: '卫兰台', title: '多层嵌套引用链·首层',
      tags: ['nested-ref', 'chain-head'],
      body: `多层引用链起点：转录与校勘见 ${ref('ANN-0008', '第二层转录')}，来源依据见 ${ref('ANN-0004')}。`,
    },
    {
      id: 'ANN-0008', org: '南京博物院', author: '卫兰台', title: '多层嵌套引用链·二层',
      tags: ['nested-ref'],
      body: `第二层引用：原始转录稿见 ${ref('ANN-0009')}，内嵌编辑片段 ${edit(byEdit(7))} 记录了断句调整。`,
    },
    {
      id: 'ANN-0009', org: '南京博物院', author: '卫兰台', title: '多层嵌套引用链·三层',
      tags: ['nested-ref', 'chain-tail'],
      body: `第三层：校勘编辑片段 ${edit(byEdit(3))}；核对所用公开资料为 [国家图书馆甲骨存档](https://www.nlc.cn/web/pub/archive/2009) 与 ${srcLink('殷墟卜辞数据库', 'https://www.cic.cn/record/9009')}。`,
    },
    {
      id: 'ANN-0010', org: '三星堆博物馆', author: '冯简之', title: '仅含内嵌编辑片段',
      tags: ['edit-only'],
      body: edit(byEdit(12)),
    },
    {
      id: 'ANN-0011', org: '上海博物馆', author: '沈砚秋', title: '全构造混合片段',
      tags: ['mixed'],
      body: [
        '# 大克鼎铭文注释（混合样例）',
        `首段包含来源链接 ${srcLink('上博青铜馆藏品页', 'https://www.shanghaimuseum.net/museum/collections/7001')} 与普通链接 [铭文拓片高清图](https://media.shanghaimuseum.net/rubbing/7001)。`,
        `次段包含相互引用 ${ref('ANN-0007', '嵌套链')} 与内嵌编辑 ${edit(byEdit(1))}，以及重复引用 ${ref('ANN-0004')}。`,
        '末段为普通结论文字，验证标题、段落、行内节点混合时的树结构。',
      ].join('\n'),
    },
    {
      id: 'ANN-0012', org: '故宫博物院', author: '王砚农', title: '多空格与制表符',
      tags: ['whitespace'],
      body: '款识  六字   三行\t篆书，字距保留作者录入时的空白，序列化不得合并。',
    },
    {
      id: 'ANN-0013', org: '苏州博物馆', author: '吴青梧', title: '仅含普通链接',
      tags: ['link-only', 'regular-link'],
      body: '[拙政园营建档案（普通链接）](https://www.szmuseum.com/collection/3001)',
    },
    {
      id: 'ANN-0014', org: '河南博物院', author: '褚云章', title: '仅含标题',
      tags: ['heading-only'],
      body: '# 莲鹤方壶注释',
    },
    {
      id: 'ANN-0015', org: '河南博物院', author: '褚云章', title: '单行空白变体',
      tags: ['boundary', 'whitespace'],
      body: ' \n ',
    },
    {
      id: 'ANN-0016', org: '中国文物信息咨询中心', author: '郑怀瑾', title: '指向缺失片段的引用',
      tags: ['missing-ref'],
      body: `该引用目标尚未入库：${ref('ANN-9999', '待补片段')}，渲染必须给出确定占位而不是抛异常。`,
    },
    {
      id: 'ANN-0017', org: '中国文物信息咨询中心', author: '郑怀瑾', title: '指向缺失编辑片段',
      tags: ['missing-edit'],
      body: `内嵌编辑编号不存在时的边界：${edit('ED-404')}，页面应显示确定性缺失标记。`,
    },
    {
      id: 'ANN-0018', org: '陕西历史博物馆', author: '顾长卿', title: '长段落布局样例',
      tags: ['long'],
      body: PROSE[0] + PROSE[1] + PROSE[2] + PROSE[3] + PROSE[12],
    },
    {
      id: 'ANN-0019', org: '故宫博物院', author: '林知远', title: '一段多来源链接',
      tags: ['multi-source'],
      body: `本结论同时依据 ${srcLink('故宫数字文物库', 'https://collection.dpm.org.cn/collection/item/20001')}、${srcLink('国家图书馆善本档案', 'https://www.nlc.cn/web/pub/archive/20002')} 与 ${srcLink('敦煌数字藏经洞', 'https://www.dha.ac.cn/digital/archive/20003')} 三家公开资料。`,
    },
    {
      id: 'ANN-0020', org: '敦煌研究院', author: '沈括之', title: 'CRLF 行尾片段',
      tags: ['crlf'],
      body: '第一行保留 CRLF 行尾。\r\n第二行同样保留。',
    },
    {
      id: 'ANN-0021', org: '上海博物馆', author: '沈砚秋', title: '转义语法字面量',
      tags: ['escape'],
      body: '作者希望展示字面量 {{not-a-ref}} 与 [not-a-link](x) 时，应使用反斜杠转义：\\{{literal}} 与 \\[literal](url)。',
    },
    {
      id: 'ANN-0022', org: '三星堆博物馆', author: '韩退之', title: '编辑片段含链接',
      tags: ['edit-with-link'],
      body: `正文内嵌编辑 ${edit(30)}，编辑片段自身包含来源链接，需递归保真。`,
    },
    {
      id: 'ANN-0023', org: '南京博物院', author: '卫兰台', title: '引用与来源交错',
      tags: ['mixed'],
      body: `先给来源 ${srcLink('南京博物院藏品库', 'https://www.njmuseum.com/collections/5001')}，再给互引 ${ref('ANN-0011')}，再给编辑 ${edit(2)}，顺序即作者输入顺序。`,
    },
    {
      id: 'ANN-0024', org: '中国文物信息咨询中心', author: '郑怀瑾', title: '全空白行与构造混合',
      tags: ['boundary', 'mixed'],
      body: `\n首段前存在一个空行。\n\n末段含 ${ref('ANN-0003')} 与 ${srcLink('登记号查询', 'https://www.cic.cn/record/77')}。\n`,
    },
  ];
}

// ---- 缺陷计划（仅生成器使用；不写入语料 JSON） ----
// 类别码与前端 audit / Node oracle 保持一致：
//   node-completed      节点被补全（冒出非作者换行）
//   attribute-added     属性被添加
//   source-link-moved   来源链接位置改变（挪到正文之外）
//   reference-bloat     引用层数导致体积膨胀
export function planForOrdinal(i) {
  if ((i >= 301 && i <= 320) || (i >= 801 && i <= 820) || (i >= 1201 && i <= 1220)) {
    return ['bloat'];
  }
  if (i >= 25 && i % 17 === 0) return ['newline', 'attrs'];
  if (i >= 25 && i % 23 === 0) return ['moved'];
  if (i >= 25 && i % 29 === 0) return ['attrs'];
  if (i >= 25 && i % 31 === 0) return ['newline'];
  return null;
}

const HEX = (rnd, n) => Array.from({ length: n }, () => '0123456789abcdef'[Math.floor(rnd() * 16)]).join('');

function escapeHtml(s) {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// 把 CNML 行转换成旧管线的 HTML 行（语义节点映射到 gsb-* 旧标签）。
function cnmlInlineToLegacyHtml(line, ctx) {
  let out = '';
  let i = 0;
  while (i < line.length) {
    const ch = line[i];
    if (ch === '\\' && i + 1 < line.length) {
      out += escapeHtml(line[i + 1]);
      i += 2;
      continue;
    }
    const srcMatch = line.startsWith('[src:', i);
    if (srcMatch) {
      const close = line.indexOf('](', i + 5);
      if (close > -1) {
        const label = line.slice(i + 5, close);
        const urlEnd = line.indexOf(')', close + 2);
        if (urlEnd > -1) {
          const url = line.slice(close + 2, urlEnd);
          ctx.sourceLinks.push({ label, url, at: i });
          out += `<a class="gsb-src" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(label)}</a>`;
          i = urlEnd + 1;
          continue;
        }
      }
    }
    if (ch === '[' ) {
      const close = line.indexOf('](', i + 1);
      if (close > -1) {
        const label = line.slice(i + 1, close);
        const urlEnd = line.indexOf(')', close + 2);
        if (urlEnd > -1) {
          const url = line.slice(close + 2, urlEnd);
          out += `<a class="gsb-link" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(label)}</a>`;
          i = urlEnd + 1;
          continue;
        }
      }
    }
    if (line.startsWith('{{ref:', i)) {
      const end = line.indexOf('}}', i + 6);
      if (end > -1) {
        const inner = line.slice(i + 6, end);
        const [id, label] = inner.split('|');
        out += `<a class="gsb-ref" data-ref="${escapeHtml(id)}" href="#/review/${escapeHtml(id)}">↗ ${escapeHtml(label || id)}</a>`;
        ctx.refs.push({ id, at: i });
        i = end + 2;
        continue;
      }
    }
    if (line.startsWith('{{edit:', i)) {
      const end = line.indexOf('}}', i + 7);
      if (end > -1) {
        const id = line.slice(i + 7, end);
        const edit = ctx.editsById.get(id);
        const body = edit ? cnmlInlineToLegacyHtml(edit.text, ctx) : `［缺失编辑片段 ${escapeHtml(id)}］`;
        out += `<span class="gsb-edit" data-edit="${escapeHtml(id)}"><span class="gsb-edit-tag">内嵌编辑</span>${body}</span>`;
        i = end + 2;
        continue;
      }
    }
    out += escapeHtml(ch);
    i += 1;
  }
  return out;
}

function cnmlBlocksToLegacyHtml(body, ctx, { prettyNewlines = false } = {}) {
  const lines = body.split('\n');
  return lines.map((line) => {
    const heading = line.startsWith('# ');
    const content = heading ? line.slice(2) : line;
    const inner = cnmlInlineToLegacyHtml(content, ctx);
    const tag = heading ? 'h2' : 'p';
    if (prettyNewlines) {
      return `<${tag} class="gsb-${heading ? 'h' : 'p'}">\n${inner}\n</${tag}>`;
    }
    return `<${tag} class="gsb-${heading ? 'h' : 'p'}">${inner}</${tag}>`;
  }).join(prettyNewlines ? '\n' : '');
}

// 旧管线递归内联展开（bloat 证据用）：引用替换为嵌套 gsb-ref-inline。
function legacyExpandHtml(body, corpusById, depth, guard = new Set()) {
  const ctx = { sourceLinks: [], refs: [], editsById: corpusById.edits };
  const lines = body.split('\n');
  return lines.map((line) => {
    const heading = line.startsWith('# ');
    const content = heading ? line.slice(2) : line;
    let html = '';
    let i = 0;
    while (i < content.length) {
      if (content.startsWith('{{ref:', i)) {
        const end = content.indexOf('}}', i + 6);
        if (end > -1) {
          const id = content.slice(i + 6, end).split('|')[0];
          const target = corpusById.fragmentsById.get(id);
          if (depth > 0 && target && !guard.has(id)) {
            const nextGuard = new Set(guard);
            nextGuard.add(id);
            const inner = legacyExpandHtml(target.body, corpusById, depth - 1, nextGuard);
            html += `<span class="gsb-ref-inline" data-ref="${id}">${inner}</span>`;
          } else {
            html += `<span class="gsb-ref-cycle" data-ref="${id}">↗ ${escapeHtml(id)}</span>`;
          }
          i = end + 2;
          continue;
        }
      }
      html += escapeHtml(content[i]);
      i += 1;
    }
    const tag = heading ? 'h2' : 'p';
    return `<${tag} class="gsb-${heading ? 'h' : 'p'}">${html}</${tag}>`;
  }).join('');
}

function buildBloatLegacyHtml(frag, corpus) {
  const expanded = legacyExpandHtml(frag.body, corpus, 3);
  const BUDGET = 24000;
  if (expanded.length <= BUDGET) return expanded;
  return `${expanded.slice(0, BUDGET)}<!--legacy-expansion-truncated-->`;
}

function buildLegacyRecord(frag, plan, corpus) {
  const rnd = rngFor(Number(frag.id.slice(4)) * 1009 + 7);
  const ctx = { sourceLinks: [], refs: [], editsById: corpus.editsById };
  const flags = new Set(plan);
  const extraRootAttrs = [];
  const extraParaAttrs = [];
  const extraAnchorAttrs = [];

  if (flags.has('attrs')) {
    extraRootAttrs.push(`data-gsb-trace="rt-${HEX(rnd, 12)}"`, `data-gsb-module="note-editor"`);
    extraParaAttrs.push('data-autofilled="true"');
    extraAnchorAttrs.push(`data-gsb-track="clk-${HEX(rnd, 8)}"`);
  }

  let bodyHtml;
  let trayHtml = '';
  if (flags.has('moved')) {
    // 先正常转换以定位来源链接，再生成“正文内丢失锚点、链接进入正文外托盘”的旧产物。
    const probeCtx = { sourceLinks: [], refs: [], editsById: corpus.editsById };
    cnmlBlocksToLegacyHtml(frag.body, probeCtx);
    const moved = probeCtx.sourceLinks[0];
    // 正文转换时把第一个来源链接 token 降级为纯标签文本。
    let reduced = frag.body;
    if (moved) {
      const tokenMatch = frag.body.match(/\[src:[^\]]+\]\([^)]+\)/);
      if (tokenMatch) {
        const token = tokenMatch[0];
        const labelMatch = token.match(/\[src:([^\]]+)\]/);
        const label = labelMatch[1];
        reduced = frag.body.replace(token, escapeHtml(label));
        trayHtml = `<div class="gsb-source-tray" data-tray="outside-body"><a class="gsb-src" href="${escapeHtml(moved.url)}" target="_blank" rel="noopener noreferrer">来源：${escapeHtml(moved.label)}</a></div>`;
      }
    }
    bodyHtml = cnmlBlocksToLegacyHtml(reduced, ctx);
    // 给正文内第一个锚点追加追踪属性（attrs 组合时）。
  } else if (flags.has('bloat')) {
    bodyHtml = buildBloatLegacyHtml(frag, corpus);
  } else {
    bodyHtml = cnmlBlocksToLegacyHtml(frag.body, ctx, { prettyNewlines: flags.has('newline') });
  }

  if (extraParaAttrs.length) {
    bodyHtml = bodyHtml.replace('<p class="gsb-p">', `<p class="gsb-p" ${extraParaAttrs.join(' ')}>`);
  }
  if (extraAnchorAttrs.length) {
    bodyHtml = bodyHtml.replace('<a class="gsb-src"', `<a class="gsb-src" ${extraAnchorAttrs.join(' ')}`);
  }

  const rootAttrs = ['class="gsb-note"', 'data-gsb-export="1"', ...extraRootAttrs].join(' ');
  // 只有 newline 缺陷计划才由旧美化序列化器注入换行；其余计划的产物不含裸换行，
  // 使每类检测签名与植入类别一一对应。
  const pretty = flags.has('newline');
  const nl = pretty ? '\n' : '';
  const trayPart = trayHtml ? (pretty ? `${nl}${trayHtml}` : trayHtml) : '';
  const payload = `<div ${rootAttrs}>${nl}<div class="gsb-body" data-gsb-body="1">${bodyHtml}</div>${trayPart}${nl}</div>`;
  return {
    dialect: 'gsb-legacy-html/1',
    exportedAt: FIXED_AT,
    payload,
  };
}

// ---- 常规生成片段 ----
function generateRegular(ordinal, edits, corpus) {
  const rnd = rngFor(ordinal);
  const id = `ANN-${pad4(ordinal)}`;
  const [org, orgCode] = ORGS[Math.floor(rnd() * ORGS.length)];
  const author = AUTHORS[Math.floor(rnd() * AUTHORS.length)];
  const [topic, topicCode] = TOPICS[Math.floor(rnd() * TOPICS.length)];
  const plan = planForOrdinal(ordinal);
  const createdAt = `2026-1${Math.floor(rnd() * 2) + 0}-${pad2(1 + Math.floor(rnd() * 27))}T${pad2(8 + Math.floor(rnd() * 10))}:${pad2(Math.floor(rnd() * 60))}:00+08:00`;

  const tags = [topicCode];
  const fragment = {
    id, org, author,
    title: `${topic}·${pad4(ordinal)}`,
    createdAt,
    updatedAt: createdAt,
    tags,
    body: '',
  };

  if (plan && plan.includes('bloat')) {
    // 显式线性多层引用链：每个区间 20 个编号 = 4 条长度 5 的链；
    // 链尾汇入内容富集中枢 ANN-0018，保证每个成员都有可膨胀的出边。
    const start = ordinal < 600 ? 301 : ordinal < 1000 ? 801 : 1201;
    const local = ordinal - start;
    const block = Math.floor(local / 5);
    const posInChain = local % 5; // 0..4
    const chainStart = start + block * 5;
    const nextId = posInChain < 4 ? `ANN-${pad4(chainStart + posInChain + 1)}` : 'ANN-0018';
    const prevId = posInChain > 0 ? `ANN-${pad4(chainStart + posInChain - 1)}` : 'ANN-0007';
    tags.push('reference-chain', `chain-${block + 1}`, `depth-${posInChain + 1}`);
    const rich = PROSE[(ordinal + posInChain) % PROSE.length] + PROSE[(ordinal * 3) % PROSE.length];
    fragment.body = [
      `${rich}`,
      `互引轮次记录：本节点引用 ${ref(nextId, `链${block + 1}-下一层`)}，并回填自 ${ref(prevId)}。`,
      posInChain === 0
        ? `重复引用同一目标以模拟反复回填：${ref(nextId)} 与 ${ref(nextId, '再次引用')}。`
        : `同层互证：${ref(prevId, '上一层')}。`,
    ].join('\n');
    return { fragment, plan };
  }

  if (plan && plan.includes('moved')) {
    tags.push('planted', 'source-link-moved');
    const url = SOURCE_URLS[ordinal % SOURCE_URLS.length].replace('{n}', String(30000 + ordinal));
    fragment.body = `关于${topic}的公开依据为${srcLink(`${org}·${topic}档案`, url)}；正文围绕该来源展开核对，链接在原稿中位于本段行内。${PROSE[ordinal % PROSE.length]}`;
    return { fragment, plan };
  }

  if (plan && plan.includes('attrs')) {
    tags.push('planted', 'attribute-added');
    const url = SOURCE_URLS[(ordinal + 3) % SOURCE_URLS.length].replace('{n}', String(40000 + ordinal));
    fragment.body = `${PROSE[ordinal % PROSE.length]}\n核对所用链接：${srcLink(`${org}公开目录`, url)}。${PROSE[(ordinal + 5) % PROSE.length]}`;
    return { fragment, plan };
  }

  if (plan && plan.includes('newline')) {
    tags.push('planted', 'node-completed');
    fragment.body = `${PROSE[ordinal % PROSE.length]}\n${PROSE[(ordinal + 2) % PROSE.length]}`;
    return { fragment, plan };
  }

  // 常规片段：按模板组合 1-3 个段落与若干行内构造。
  const paraCount = 1 + Math.floor(rnd() * 3);
  const paras = [];
  for (let p = 0; p < paraCount; p += 1) {
    let para = PROSE[Math.floor(rnd() * PROSE.length)];
    const roll = rnd();
    if (roll < 0.34) {
      const url = SOURCE_URLS[Math.floor(rnd() * SOURCE_URLS.length)].replace('{n}', String(50000 + ordinal * 7 + p));
      const label = `${org}${TOPICS[Math.floor(rnd() * TOPICS.length)][0]}${pad4(ordinal + p)}`;
      const at = Math.floor(rnd() * Math.max(1, para.length - 20));
      para = para.slice(0, at) + srcLink(label, url) + para.slice(at);
    } else if (roll < 0.5) {
      const target = 1 + Math.floor(rnd() * Math.min(24, ordinal - 1));
      para += ` 相关片段 ${ref(`ANN-${pad4(target)}`)}。`;
      if (rnd() < 0.35) para += ` 同条重复引用 ${ref(`ANN-${pad4(target)}`, '副本')}。`;
    } else if (roll < 0.62) {
      para += ` 内嵌编辑 ${edit(`ED-${pad4(1 + Math.floor(rnd() * edits.length))}`)}。`;
    } else if (roll < 0.72) {
      para += ` 普通链接 [工作记录](https://notes.example.org/n/${ordinal}-${p})。`;
    }
    paras.push(para);
  }
  if (rnd() < 0.18) paras.unshift(`# ${topic}·${pad4(ordinal)}`);
  fragment.body = paras.join('\n');
  return { fragment, plan: null };
}

function pad2(n) {
  return String(n).padStart(2, '0');
}

function buildCorpus(count) {
  const edits = makeEdits();
  const fragments = fixedFragments(edits).map((fragment) => ({
    createdAt: FIXED_AT,
    updatedAt: FIXED_AT,
    ...fragment,
  }));
  const fragmentsById = new Map(fragments.map((f) => [f.id, f]));
  const editsById = new Map(edits.map((e) => [e.id, e]));
  const corpus = {
    schema: 'cnote-corpus/v1',
    generatedAt: FIXED_AT,
    seed: SEED,
    count,
    edits,
    fragments,
    editsById,
    fragmentsById,
  };
  const manifest = [];
  for (let ordinal = 25; ordinal <= count; ordinal += 1) {
    const { fragment, plan } = generateRegular(ordinal, edits, corpus);
    fragments.push(fragment);
    fragmentsById.set(fragment.id, fragment);
    if (plan) manifest.push({ id: fragment.id, ordinal, plan, org: fragment.org });
  }
  // 第二阶段：全集索引就绪后再生成旧管线序列化证据，保证引用展开可解析到全部目标。
  for (const entry of manifest) {
    const fragment = fragmentsById.get(entry.id);
    fragment.legacy = buildLegacyRecord(fragment, entry.plan, corpus);
  }
  // Map 不能直接 JSON 序列化；输出纯数据对象。
  const plain = {
    schema: corpus.schema,
    generatedAt: corpus.generatedAt,
    seed: corpus.seed,
    count: corpus.count,
    edits: corpus.edits,
    fragments: corpus.fragments,
  };
  return { corpus: plain, manifest };
}

function main() {
  mkdirSync(resolve(ROOT, 'corpus'), { recursive: true });
  mkdirSync(resolve(ROOT, 'artifacts'), { recursive: true });
  const base = buildCorpus(500);
  const scale = buildCorpus(1500);
  const basePath = resolve(ROOT, 'corpus/annotations.json');
  const scalePath = resolve(ROOT, 'corpus/annotations-3x.json');
  writeFileSync(basePath, JSON.stringify(base.corpus, null, 2) + '\n', 'utf8');
  writeFileSync(scalePath, JSON.stringify(scale.corpus, null, 2) + '\n', 'utf8');
  const manifestPath = resolve(ROOT, 'artifacts/plant-manifest.json');
  writeFileSync(manifestPath, JSON.stringify({
    generatedAt: FIXED_AT,
    base: { file: 'corpus/annotations.json', count: base.corpus.fragments.length, planted: base.manifest },
    scale3x: { file: 'corpus/annotations-3x.json', count: scale.corpus.fragments.length, planted: scale.manifest },
  }, null, 2) + '\n', 'utf8');
  const hash = (p) => createHash('sha256').update(readFileSync(p)).digest('hex');
  console.log(`corpus base: ${base.corpus.fragments.length} fragments, ${base.manifest.length} planted -> ${basePath}`);
  console.log(`corpus 3x:   ${scale.corpus.fragments.length} fragments, ${scale.manifest.length} planted -> ${scalePath}`);
  console.log(`sha256 base: ${hash(basePath)}`);
  console.log(`sha256 3x:   ${hash(scalePath)}`);
}

main();
