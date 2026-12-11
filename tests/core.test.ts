import { describe, expect, it } from 'vitest';
import { parseMathExpression, countShapeTags, shapeVisibleText } from '../src/core/math.js';
import { parseCaptionDocument, classifyUrl } from '../src/core/markup.js';
import { adjudicateFragment, scanFragment } from '../src/core/security.js';
import type { SerializedNode } from '../src/core/types.js';

function findElements(node: SerializedNode, predicate: (element: Extract<SerializedNode, { nodeType: 'element' }>) => boolean): Array<Extract<SerializedNode, { nodeType: 'element' }>> {
  if (node.nodeType === 'text') return [];
  const self = predicate(node) ? [node] : [];
  return [...self, ...node.children.flatMap((child) => findElements(child, predicate))];
}

describe('数学记号层级与退出边界', () => {
  it('解析分式、上下标和嵌套分式并保留层级', () => {
    const simple = parseMathExpression('\\frac{1}{2}');
    expect(simple.tag).toBe('mfrac');
    expect(countShapeTags(simple, 'mfrac')).toBe(1);
    expect(shapeVisibleText(simple).replace(/\s+/g, '')).toBe('12');

    const nested = parseMathExpression('\\frac{\\frac{a}{b}}{\\frac{c}{d}}');
    expect(countShapeTags(nested, 'mfrac')).toBe(3);
    expect(nested.tag).toBe('mfrac');
    expect(nested.children?.[0]?.tag).toBe('mfrac');
    expect(nested.children?.[1]?.tag).toBe('mfrac');

    const scripts = parseMathExpression('x_{i+1}^{2}');
    expect(countShapeTags(scripts, 'msub')).toBe(1);
    expect(countShapeTags(scripts, 'msup')).toBe(1);
  });

  it('数学闭合符后的正文是公式节点的兄弟文本而不是公式子树', () => {
    const document = parseCaptionDocument('图版 3：$\\frac{a}{b}$ 之后的正文必须可见且在公式外。');
    expect(document.mathRoots).toHaveLength(1);
    const root = document.root as Extract<SerializedNode, { nodeType: 'element' }>;
    const paragraph = root.children[0];
    expect(paragraph.nodeType).toBe('element');
    if (paragraph.nodeType !== 'element') throw new Error('缺少段落');
    const mathIndex = paragraph.children.findIndex((child) => child.nodeType === 'element' && child.tag === 'math');
    expect(mathIndex).toBeGreaterThan(0);
    const afterMath = paragraph.children.slice(mathIndex + 1).map((child) => child.nodeType === 'text' ? child.text : '').join('');
    expect(afterMath).toContain('之后的正文必须可见且在公式外');
    const math = paragraph.children[mathIndex];
    if (math.nodeType !== 'element') throw new Error('缺少 math');
    expect(math.namespace).toBe('http://www.w3.org/1998/Math/MathML');
    expect(JSON.stringify(math)).not.toContain('之后的正文');
  });

  it('支持 $$、\\(\\) 与 \\[\\] 三种边界', () => {
    expect(parseCaptionDocument('$$x=1$$').mathRoots[0]?.display).toBe(true);
    expect(parseCaptionDocument('\\(x=1\\)').mathRoots[0]?.delimiter).toBe('\\(');
    expect(parseCaptionDocument('\\[x=1\\]').mathRoots[0]?.display).toBe(true);
  });

  it('空片段和重复段落有确定边界且不产生相邻合并', () => {
    const empty = parseCaptionDocument('   \n\t ');
    const emptyRoot = empty.root as Extract<SerializedNode, { nodeType: 'element' }>;
    expect(emptyRoot.attrs['data-boundary']).toBe('empty');
    expect(emptyRoot.children).toEqual([]);
    expect(empty.paragraphCount).toBe(0);

    const repeated = parseCaptionDocument('同一段图注。\n\n同一段图注。');
    expect(repeated.paragraphCount).toBe(2);
    const repeatedRoot = repeated.root as Extract<SerializedNode, { nodeType: 'element' }>;
    expect(repeatedRoot.children).toHaveLength(2);
    expect(repeatedRoot.children.every((child) => child.nodeType === 'element' && child.tag === 'p')).toBe(true);
  });

  it('受控 SVG 标记进入 SVG 命名空间且不含外部引用', () => {
    const document = parseCaptionDocument('[[svg:chart:FIG-1|高程曲线]]');
    expect(document.svgRoots).toHaveLength(1);
    const svg = findElements(document.root, (element) => element.tag === 'svg')[0];
    expect(svg.namespace).toBe('http://www.w3.org/2000/svg');
    expect(svg.attrs.xmlns).toBe('http://www.w3.org/2000/svg');
    expect(findElements(document.root, (element) => element.attrs.href !== undefined || element.attrs['xlink:href'] !== undefined)).toHaveLength(0);
  });

  it('站内相对链接归一为根路径，危险协议被分类拦截', () => {
    expect(classifyUrl('figures/FIG-001').kind).toBe('relative');
    expect(classifyUrl('/figures/FIG-001').kind).toBe('station');
    expect(classifyUrl('javascript:alert(1)').kind).toBe('dangerous');
    expect(classifyUrl('https://partner.example/x').kind).toBe('external');
  });
});

describe('安全扫描与可定位裁定', () => {
  it('定位脚本、事件属性、外来命名空间和链接写法', () => {
    const scriptIssues = scanFragment('<script>alert(1)</script>');
    expect(scriptIssues.map((issue) => issue.code)).toContain('SCRIPT_TAG');
    expect(scriptIssues[0]?.category).toBe('event-attribute');
    expect(scriptIssues[0]?.location.line).toBe(1);
    expect(scriptIssues[0]?.location.offsetStart).toBe(0);

    const eventIssues = scanFragment('<p onclick="alert(1)">图注</p>');
    const event = eventIssues.find((issue) => issue.code === 'EVENT_HANDLER_ATTRIBUTE');
    expect(event).toBeTruthy();
    expect(event?.location.token).toBe('onclick');
    expect(event?.location.offsetStart).toBeGreaterThan(0);

    const foreignIssues = scanFragment('<svg xmlns="http://www.w3.org/2000/svg"><image href="https://evil.example/x.png"/></svg>');
    expect(foreignIssues.some((issue) => issue.category === 'foreign-namespace-element')).toBe(true);
    expect(foreignIssues.some((issue) => issue.category === 'link-writing' && issue.code === 'EXTERNAL_ATTRIBUTE_URL')).toBe(true);

    const mathIssues = scanFragment('$\\frac{<b>1</b>}{2}$');
    const nested = mathIssues.find((issue) => issue.code === 'MATH_NESTED_MARKUP');
    expect(nested?.category).toBe('math-nested-markup');
    expect(nested?.location.token).toBe('b');

    const linkIssues = scanFragment('[详情](javascript:alert(1))');
    expect(linkIssues[0]?.category).toBe('link-writing');
    expect(linkIssues[0]?.severity).toBe('reject');
  });

  it(' benign foreign namespace mismatch is rewrite rather than silent public', () => {
    const result = adjudicateFragment({
      id: 'TEST-FOREIGN-BENIGN',
      batch: 'base',
      ordinal: 1,
      carrier: 'figure',
      partner: '测试机构',
      figureNo: 'T1',
      kind: 'suspicious',
      text: '<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>',
    });
    expect(result.verdict).toBe('rewrite');
    expect(result.issues.every((issue) => issue.location.line >= 1 && issue.location.offsetEnd > issue.location.offsetStart)).toBe(true);
  });
});
