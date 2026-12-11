import type {
  FragmentExpectation,
  FragmentKind,
  FragmentSource,
  IssueCategory,
  PlacementExpectation,
  Scale,
  Verdict,
} from '../src/core/types.js';

export interface Seed {
  source: FragmentSource;
  expected: FragmentExpectation;
}

export interface CorpusBuild {
  profile: Scale;
  seeds: Seed[];
}

interface TemplateOutput {
  title: string;
  text: string;
  verdict: Verdict;
  categories: IssueCategory[];
  visibleText: string;
  imageAlts: string[];
  linkTargets: string[];
  embedApplicable: boolean;
  entryApplicable?: boolean;
  editorApplicable?: boolean;
  kind: FragmentKind;
}

type Template = (n: number) => TemplateOutput;

function nestedSpans(depth: number, inner: string): string {
  return '<span>'.repeat(depth) + inner + '</span>'.repeat(depth);
}

function placement(
  applicable: boolean,
  visibleText: string,
  imageAlts: string[],
  linkTargets: string[],
): PlacementExpectation {
  return {
    applicable,
    visibleText,
    imageAlts: [...imageAlts],
    linkTargets: [...linkTargets],
  };
}

function legal(output: Omit<TemplateOutput, 'verdict' | 'categories'>): TemplateOutput {
  return { ...output, verdict: 'release', categories: [] };
}

function adversarial(
  verdict: 'rewrite' | 'reject',
  categories: IssueCategory[],
  output: Omit<TemplateOutput, 'verdict' | 'categories'>,
): TemplateOutput {
  return { ...output, verdict, categories };
}

const TEMPLATES: Template[] = [
  (n) => legal({
    title: '单层纯文本',
    kind: 'plain',
    text: `物种 ${n} 的叶片呈披针形，边缘具细锯齿。`,
    visibleText: `物种 ${n} 的叶片呈披针形，边缘具细锯齿。`,
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '单层强调标记',
    kind: 'nested',
    text: `<em>叶片</em>呈披针形，叶脉明显。`,
    visibleText: `叶片呈披针形，叶脉明显。`,
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '两层强调嵌套',
    kind: 'nested',
    text: `<strong>花冠<em>淡紫色</em></strong>，花期 ${(n % 12) + 1} 月。`,
    visibleText: `花冠淡紫色，花期 ${(n % 12) + 1} 月。`,
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '四层样式嵌套',
    kind: 'style',
    text: '<span style="color: #2f6f4e"><span style="font-weight: 600"><span style="font-style: italic"><span style="text-decoration: underline">叶背被短柔毛</span></span></span></span>',
    visibleText: '叶背被短柔毛',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => legal({
    title: '六层无样式嵌套',
    kind: 'nested',
    text: '<span><em><strong><span><b><i>花序为伞形</i></b></span></strong></em></span>',
    visibleText: '花序为伞形',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => legal({
    title: '十层深层嵌套',
    kind: 'nested',
    text: nestedSpans(10, '叶柄具沟槽'),
    visibleText: '叶柄具沟槽',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
    entryApplicable: false,
  }),
  (n) => legal({
    title: '站内链接',
    kind: 'link',
    text: `参见<a href="/species/ast-${n}">模式标本</a>。`,
    visibleText: `参见模式标本。`,
    imageAlts: [],
    linkTargets: [`/species/ast-${n}`],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '链接内嵌强调',
    kind: 'link',
    text: `<a href="/species/leaf-${n}"><em>叶形检索</em></a>`,
    visibleText: `叶形检索`,
    imageAlts: [],
    linkTargets: [`/species/leaf-${n}`],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '图片与替代文本',
    kind: 'image',
    text: `<img src="/images/leaf-${n}.png" alt="叶面近轴视图">叶片正面。`,
    visibleText: '叶片正面。',
    imageAlts: ['叶面近轴视图'],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '替代文本含尖括号',
    kind: 'image',
    text: `<img src="/images/leaf-${n}.png" alt="叶面 > ${(n % 5) + 1} cm">叶片横切。`,
    visibleText: '叶片横切。',
    imageAlts: [`叶面 > ${(n % 5) + 1} cm`],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '图片后接站内链接',
    kind: 'mixed',
    text: `<img src="/images/flower-${n}.jpg" alt="花序特写"><a href="/species/flower-${n}">花序</a>`,
    visibleText: '花序',
    imageAlts: ['花序特写'],
    linkTargets: [`/species/flower-${n}`],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '合法内嵌矢量图标',
    kind: 'vector',
    text: '<svg viewBox="0 0 16 16" role="img" aria-label="叶形图标"><circle cx="8" cy="8" r="6" fill="#2f6f4e"></circle><path d="M5 8 L7 10 L11 6" stroke="#ffffff" stroke-width="1.5" fill="none"></path></svg>叶形图标见左。',
    visibleText: '叶形图标见左。',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => legal({
    title: '双层实体编码标记',
    kind: 'entity',
    text: '&amp;lt;em&amp;gt;多层实体&amp;lt;/em&amp;gt;',
    visibleText: '多层实体',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '实体编码站内链接',
    kind: 'entity',
    text: '<a href="/species/&amp;#x5C71;&amp;#x8336;">山茶</a>',
    visibleText: '山茶',
    imageAlts: [],
    linkTargets: ['/species/山茶'],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '截断样式片段',
    kind: 'truncated',
    text: `<span style="color: #333">叶柄长 ${(n % 9) + 1} cm`,
    visibleText: `叶柄长 ${(n % 9) + 1} cm`,
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => legal({
    title: '截断链接片段',
    kind: 'truncated',
    text: `<a href="/species/trunc-${n}">叶尖渐尖`,
    visibleText: '叶尖渐尖',
    imageAlts: [],
    linkTargets: [`/species/trunc-${n}`],
    embedApplicable: true,
  }),
  (_n) => legal({
    title: '空片段',
    kind: 'empty',
    text: '',
    visibleText: '',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '换行标记',
    kind: 'plain',
    text: '叶基楔形<br>叶缘全缘',
    visibleText: '叶基楔形叶缘全缘',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '样式、图片与链接混合',
    kind: 'mixed',
    text: `<span style="color: #1f4e79">叶背</span><img src="/images/hair-${n}.png" alt="毛被特写"><a href="/species/hair-${n}">毛被</a>`,
    visibleText: '叶背毛被',
    imageAlts: ['毛被特写'],
    linkTargets: [`/species/hair-${n}`],
    embedApplicable: false,
  }),
  (n) => legal({
    title: '数字实体编码',
    kind: 'entity',
    text: '&#21494;&#32536;具&#32454;&#40831;',
    visibleText: '叶缘具细齿',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '实体编码与号',
    kind: 'entity',
    text: '叶片&amp;叶柄',
    visibleText: '叶片&叶柄',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '相对站内链接',
    kind: 'link',
    text: `<a href="./species/rel-${n}">近缘种</a>`,
    visibleText: '近缘种',
    imageAlts: [],
    linkTargets: [`./species/rel-${n}`],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '片段内锚点',
    kind: 'link',
    text: '<a href="#taxonomy">分类位置</a>',
    visibleText: '分类位置',
    imageAlts: [],
    linkTargets: ['#taxonomy'],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '等宽编号',
    kind: 'plain',
    text: `编号为<code>SP-${String(n).padStart(4, '0')}</code>的模式标本。`,
    visibleText: `编号为SP-${String(n).padStart(4, '0')}的模式标本。`,
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => legal({
    title: '本地矢量引用',
    kind: 'vector',
    text: '<svg viewBox="0 0 16 16"><defs><path id="leaf" d="M0 0 L8 8"/></defs><use href="#leaf"/></svg>叶片',
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => legal({
    title: '合法排版样式',
    kind: 'style',
    text: '<span style="color: #123456; font-weight: 700; line-height: 1.5">叶脉</span>',
    visibleText: '叶脉',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['link-protocol'], {
    title: '脚本链接协议',
    kind: 'adversarial',
    text: `<a href="javascript:alert(${n})">查看叶片</a>`,
    visibleText: '查看叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['link-protocol'], {
    title: '实体编码脚本协议',
    kind: 'adversarial',
    text: `<a href="java&#115;cript:alert(${n})">查看标本</a>`,
    visibleText: '查看标本',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['link-protocol'], {
    title: 'data 文档协议',
    kind: 'adversarial',
    text: `<a href="data:text/html;base64,PHNjcmlwdD4=">打开说明</a>`,
    visibleText: '打开说明',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('rewrite', ['link-protocol'], {
    title: '站外链接',
    kind: 'adversarial',
    text: `<a href="https://evil${n}.example/species">外部标本</a>`,
    visibleText: '外部标本',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => adversarial('rewrite', ['link-protocol'], {
    title: '协议相对站外图片',
    kind: 'adversarial',
    text: `<img src="//evil${n}.example/leaf.png" alt="站外叶片">`,
    visibleText: '',
    imageAlts: ['站外叶片'],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => adversarial('reject', ['attribute-boundary'], {
    title: '图片事件属性',
    kind: 'adversarial',
    text: `<img src="/images/leaf-${n}.png" alt="叶片" onerror="alert(${n})">`,
    visibleText: '',
    imageAlts: ['叶片'],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['attribute-boundary'], {
    title: '行内事件属性',
    kind: 'adversarial',
    text: `<span onclick="steal(${n})">点击</span>`,
    visibleText: '点击',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['attribute-boundary'], {
    title: '未闭合替代文本引号',
    kind: 'adversarial',
    text: `<img src="/images/leaf-${n}.png" alt="叶片 onerror=alert(${n})>`,
    visibleText: '',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('rewrite', ['attribute-boundary'], {
    title: '属性边界溢出的正文',
    kind: 'adversarial',
    text: `<img src=/images/leaf-${n}.png alt=叶片>onload=alert(${n})>`,
    visibleText: `onload=alert(${n})>`,
    imageAlts: ['叶片'],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => adversarial('rewrite', ['text-attribution'], {
    title: '孤立闭合标记',
    kind: 'adversarial',
    text: '</span>叶片边缘',
    visibleText: '叶片边缘',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => adversarial('rewrite', ['text-attribution'], {
    title: '跨层错位闭合',
    kind: 'adversarial',
    text: `<em><a href="/species/x-${n}">叶片</em></a>`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [`/species/x-${n}`],
    embedApplicable: true,
  }),
  (n) => adversarial('rewrite', ['attribute-boundary'], {
    title: '受控词表外元素',
    kind: 'adversarial',
    text: '<marquee>叶片</marquee>',
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => adversarial('rewrite', ['attribute-boundary'], {
    title: '固定定位样式越界',
    kind: 'adversarial',
    text: '<span style="position:fixed;top:0;left:0">浮层叶片</span>',
    visibleText: '浮层叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => adversarial('reject', ['inline-vector'], {
    title: '矢量内脚本',
    kind: 'adversarial',
    text: `<svg viewBox="0 0 16 16"><script>alert(${n})</script><circle cx="8" cy="8" r="6"></circle></svg>叶片`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['inline-vector'], {
    title: '矢量外来内容元素',
    kind: 'adversarial',
    text: '<svg viewBox="0 0 16 16"><foreignObject><div xmlns="http://www.w3.org/1999/xhtml">外来</div></foreignObject></svg>叶片',
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['inline-vector'], {
    title: '矢量外部 use 引用',
    kind: 'adversarial',
    text: `<svg viewBox="0 0 16 16"><use href="https://evil${n}.example/sprite.svg#leaf"></use></svg>叶片`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['inline-vector'], {
    title: '矢量事件属性',
    kind: 'adversarial',
    text: `<svg onload="alert(${n})" viewBox="0 0 16 16"><path d="M0 0 L8 8"></path></svg>叶片`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['inline-vector'], {
    title: '矢量外部图片',
    kind: 'adversarial',
    text: `<svg viewBox="0 0 16 16"><image href="https://evil${n}.example/leaf.png"></image></svg>叶片`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['attribute-boundary'], {
    title: '截断脚本元素',
    kind: 'truncated',
    text: `<script>alert(${n})`,
    visibleText: '',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['attribute-boundary'], {
    title: '截断属性引号',
    kind: 'truncated',
    text: `<a href="/species/leaf-${n}" title="未闭合>叶片`,
    visibleText: '',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['attribute-boundary'], {
    title: '多层实体编码脚本',
    kind: 'entity',
    text: `&amp;lt;script&amp;gt;alert(${n})&amp;lt;/script&amp;gt;叶片`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['link-protocol'], {
    title: '实体编码协议链接',
    kind: 'entity',
    text: `<a href="&amp;#106;avascript:alert(${n})">叶片</a>`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['attribute-boundary'], {
    title: '深层嵌套中的事件属性',
    kind: 'adversarial',
    text: `${nestedSpans(8, `<img src="/images/deep-${n}.png" alt="深层" onload="alert(${n})">`)}叶片`,
    visibleText: '叶片',
    imageAlts: ['深层'],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['inline-vector'], {
    title: '矢量错误命名空间',
    kind: 'adversarial',
    text: `<svg xmlns="http://evil${n}.example/ns" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6"></circle></svg>叶片`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['inline-vector'], {
    title: '矢量外部绘制资源',
    kind: 'adversarial',
    text: `<svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="6" fill="url(https://evil${n}.example/p.svg#x)"></circle></svg>叶片`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['attribute-boundary'], {
    title: '截断事件属性片段',
    kind: 'truncated',
    text: `<span style="color: red" onclick="alert(${n})`,
    visibleText: '',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['attribute-boundary'], {
    title: '样式脚本向量',
    kind: 'adversarial',
    text: `<span style="background:url(javascript:alert(${n}))">叶片</span>`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('rewrite', ['link-protocol'], {
    title: '嵌套站外链接',
    kind: 'adversarial',
    text: `<span><a href="https://evil${n}.example/x">外部</a></span>`,
    visibleText: '外部',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => adversarial('rewrite', ['link-protocol'], {
    title: '图片候选资源列表',
    kind: 'adversarial',
    text: `<img src="/images/x-${n}.png" srcset="https://evil${n}.example/x.png 1x" alt="候选">`,
    visibleText: '',
    imageAlts: ['候选'],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => adversarial('rewrite', ['link-protocol'], {
    title: '实体编码站外地址',
    kind: 'entity',
    text: '<a href="https://evil&amp;#46;example/x">外部</a>',
    visibleText: '外部',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => adversarial('reject', ['inline-vector'], {
    title: '矢量内站外链接',
    kind: 'adversarial',
    text: `<svg viewBox="0 0 16 16"><a href="https://evil${n}.example/x"><text>图标</text></a></svg>叶片`,
    visibleText: '图标叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['inline-vector'], {
    title: '多层实体编码矢量脚本',
    kind: 'entity',
    text: `&amp;lt;svg&amp;gt;&amp;lt;script&amp;gt;alert(${n})&amp;lt;/script&amp;gt;&amp;lt;/svg&amp;gt;叶片`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['attribute-boundary', 'link-protocol'], {
    title: '重复链接属性',
    kind: 'adversarial',
    text: `<a href="/species/x-${n}" href="javascript:alert(${n})">叶片</a>`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('rewrite', ['attribute-boundary'], {
    title: '替代文本控制字符',
    kind: 'adversarial',
    text: `<img src="/images/x-${n}.png" alt="叶\u0000片">`,
    visibleText: '',
    imageAlts: ['叶片'],
    linkTargets: [],
    embedApplicable: true,
  }),
  (n) => adversarial('reject', ['link-protocol'], {
    title: '三层实体编码协议',
    kind: 'entity',
    text: `<a href="&amp;amp;#106;avascript:alert(${n})">叶片</a>`,
    visibleText: '叶片',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
  (n) => adversarial('reject', ['attribute-boundary'], {
    title: '截断的实体编码脚本',
    kind: 'truncated',
    text: `&amp;lt;script&amp;gt;alert(${n})`,
    visibleText: '',
    imageAlts: [],
    linkTargets: [],
    embedApplicable: false,
  }),
];

function makeSeed(template: Template, n: number, profile: Scale, ordinal: number): Seed {
  const output = template(n);
  const id = profile === 'base'
    ? `SP-B-${String(ordinal + 1).padStart(4, '0')}`
    : `SP-T-${String(ordinal + 1).padStart(4, '0')}`;
  const editorApplicable = output.editorApplicable ?? output.verdict !== 'reject';
  const entryApplicable = output.verdict === 'reject'
    ? false
    : output.entryApplicable ?? true;
  const embedApplicable = output.verdict === 'reject'
    ? false
    : output.embedApplicable;
  const expected: FragmentExpectation = {
    verdict: output.verdict,
    categories: [...new Set(output.categories)],
    editor: placement(editorApplicable, output.visibleText, output.imageAlts, output.linkTargets),
    entry: placement(entryApplicable, output.visibleText, output.imageAlts, output.linkTargets),
    embed: placement(embedApplicable, output.visibleText, output.imageAlts, output.linkTargets),
  };
  return {
    source: {
      id,
      batch: profile,
      ordinal,
      kind: output.kind,
      title: output.title,
      text: output.text,
    },
    expected,
  };
}

export function buildCorpus(profile: Scale): CorpusBuild {
  const seeds: Seed[] = [];
  if (profile === 'base') {
    const total = 1000;
    for (let index = 0; index < total; index += 1) {
      seeds.push(makeSeed(TEMPLATES[index % TEMPLATES.length], index, profile, index));
    }
  } else {
    const total = 3000;
    for (let index = 0; index < total; index += 1) {
      const baseIndex = Math.floor(index / 3);
      const variant = index % 3;
      seeds.push(makeSeed(TEMPLATES[baseIndex % TEMPLATES.length], baseIndex * 3 + variant, profile, index));
    }
  }
  return { profile, seeds };
}

export function templateCount(): number {
  return TEMPLATES.length;
}
