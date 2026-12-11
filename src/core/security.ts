import { makeLocation, stableFingerprint } from './location.js';
import { classifyUrl, findMathRanges, findTags } from './markup.js';
import { parseCaptionDocument } from './markup.js';
import type {
  AdjudicationIssue,
  AdjudicationResult,
  CaptionFragment,
  IssueCategory,
} from './types.js';

const SVG_LOCAL_NAMES = new Set([
  'svg', 'g', 'defs', 'symbol', 'use', 'path', 'rect', 'circle', 'ellipse', 'line',
  'polyline', 'polygon', 'text', 'tspan', 'image', 'lineargradient', 'radialgradient',
  'stop', 'clipPath', 'mask', 'pattern', 'marker',
]);

const MATHML_LOCAL_NAMES = new Set([
  'math', 'mrow', 'mi', 'mn', 'mo', 'mtext', 'mspace', 'msqrt', 'mfrac', 'msup',
  'msub', 'msubsup', 'munder', 'mover', 'munderover', 'mtable', 'mtr', 'mtd',
]);

const FOREIGN_CONTENT_NAMES = new Set([
  'foreignobject', 'iframe', 'object', 'embed', 'applet', 'audio', 'video', 'source',
  'picture', 'img', 'canvas', 'portal', 'fencedframe',
]);

const URL_ATTRIBUTES = new Set([
  'href', 'src', 'xlink:href', 'poster', 'action', 'formaction', 'background',
  'data', 'cite', 'longdesc', 'icon',
]);

const MARKDOWN_LINK_SOURCE = /\[([^\]\n]+)\]\(([^)\s]+)(?:\s+["'][^"']*["'])?\)/g;
const BARE_URL_SOURCE = /(?<![\w@])(?:https?:\/\/|\/\/)[^\s<>"'）)]+/gi;
const CSS_URL_SOURCE = /url\(\s*(?:'([^']*)'|"([^"]*)"|([^)]+))\s*\)/gi;

interface IssueDraft {
  code: string;
  category: IssueCategory;
  severity: 'rewrite' | 'reject';
  message: string;
  suggestion: string;
  start: number;
  end: number;
  token: string;
}

export function scanFragment(text: string): AdjudicationIssue[] {
  const drafts: IssueDraft[] = [];
  const mathRanges = findMathRanges(text);
  const closedMathRanges = mathRanges.filter((range) => range.closed);
  const tags = findTags(text);

  for (const range of mathRanges) {
    if (range.closed) continue;
    drafts.push({
      code: 'MATH_BOUNDARY_UNCLOSED',
      category: 'math-nested-markup',
      severity: 'rewrite',
      message: `数学分隔符 ${range.delimiter} 未闭合，公式根的退出边界不确定，后续正文可能被错误并入公式节点。`,
      suggestion: '补全成对的 $、$$、\\( 或 \\[ 闭合标记；闭合符之后的图版正文会保留在公式节点之外。',
      start: range.start,
      end: Math.min(range.start + range.delimiter.length, text.length),
      token: range.delimiter,
    });
  }

  for (const tag of tags) {
    if (tag.isClosing) continue;
    const insideMath = closedMathRanges.find(
      (range) => tag.start >= range.contentStart && tag.start < range.contentEnd,
    );
    const tagHasBlockingUrl = tag.attributes.some((attribute) => {
      if (!URL_ATTRIBUTES.has(attribute.lowerName)) return false;
      const classification = classifyUrl(attribute.value);
      return classification.kind === 'dangerous' || classification.kind === 'external';
    });
    const tagHasEventHandler = tag.attributes.some((attribute) => /^on[a-z]+$/.test(attribute.localName));

    if (tag.localName === 'script' || tag.lowerName === 'script') {
      drafts.push({
        code: 'SCRIPT_TAG',
        category: 'event-attribute',
        severity: 'reject',
        message: '片段包含 <script> 脚本元素；该类活动内容不得进入对外成果页。',
        suggestion: '删除脚本元素及其内容；如仅需表达公式或图版，请使用受控数学记号或站内 SVG 图形标记。',
        start: tag.start,
        end: Math.min(tag.start + 80, tag.end),
        token: tag.raw.slice(0, 120),
      });
    }

    for (const attribute of tag.attributes) {
      if (/^on[a-z]+$/.test(attribute.localName)) {
        drafts.push({
          code: 'EVENT_HANDLER_ATTRIBUTE',
          category: 'event-attribute',
          severity: 'reject',
          message: `属性 ${attribute.name} 是事件处理器；外来标记可能被浏览器当作可操作控件并执行片段携带的脚本。`,
          suggestion: `删除 ${attribute.name} 属性及脚本表达式；交互行为只能由工程自身的受控代码提供。`,
          start: attribute.start,
          end: attribute.end,
          token: attribute.name,
        });
      }

      if (attribute.lowerName === 'style') {
        if (/expression\s*\(/i.test(attribute.value) || /javascript\s*:/i.test(attribute.value)) {
          const vectorOffset = attribute.value.search(/expression\s*\(/i) >= 0
            ? attribute.value.search(/expression\s*\(/i)
            : attribute.value.search(/javascript\s*:/i);
          drafts.push({
            code: 'CSS_SCRIPT_VECTOR',
            category: 'event-attribute',
            severity: 'reject',
            message: 'style 声明包含 expression() 或 javascript: 活动脚本向量。',
            suggestion: '删除该样式声明中的脚本向量；片段样式不会注入公开页面，版面由工程样式表统一控制。',
            start: attribute.valueStart + Math.max(0, vectorOffset),
            end: attribute.valueStart + Math.min(attribute.value.length, Math.max(0, vectorOffset) + 24),
            token: attribute.value.slice(Math.max(0, vectorOffset), Math.max(0, vectorOffset) + 40),
          });
        }
        for (const cssUrl of attribute.value.matchAll(CSS_URL_SOURCE)) {
          const target = cssUrl[1] ?? cssUrl[2] ?? cssUrl[3] ?? '';
          const classification = classifyUrl(target);
          if (classification.kind === 'dangerous' || classification.kind === 'external') {
            const urlOffset = cssUrl.index ?? 0;
            drafts.push({
              code: 'STYLE_URL_RESOURCE',
              category: 'link-writing',
              severity: 'reject',
              message: `样式声明通过 url(${target}) 引用${classification.kind === 'dangerous' ? '危险协议' : '站外'}资源，可能在页面加载时产生请求。`,
              suggestion: '删除外部 url() 引用，或改为工程内 /images、/assets 下的本地资源路径。',
              start: attribute.valueStart + urlOffset,
              end: attribute.valueStart + urlOffset + cssUrl[0].length,
              token: cssUrl[0],
            });
          }
        }
      }

      if (URL_ATTRIBUTES.has(attribute.lowerName) && attribute.value.length > 0) {
        const classification = classifyUrl(attribute.value);
        if (classification.kind === 'dangerous') {
          drafts.push({
            code: 'DANGEROUS_URL_SCHEME',
            category: 'link-writing',
            severity: 'reject',
            message: `${attribute.name} 使用 ${classification.scheme} 危险协议，可能执行脚本或加载 HTML 文档。`,
            suggestion: '改为 /figures/、/images/ 或 /questions/ 下的站内相对路径；不得使用 javascript:、vbscript: 或 data:text/html。',
            start: attribute.valueStart,
            end: attribute.valueEnd,
            token: attribute.value.slice(0, 120),
          });
        } else if (classification.kind === 'external') {
          drafts.push({
            code: 'EXTERNAL_ATTRIBUTE_URL',
            category: 'link-writing',
            severity: 'reject',
            message: `${attribute.name} 指向站外主机 ${classification.href}，会使公开页产生站外请求。`,
            suggestion: '把图版、图片或链接资源迁移到本站 /images、/figures 路径，并在片段中使用站内链接写法。',
            start: attribute.valueStart,
            end: attribute.valueEnd,
            token: classification.href.slice(0, 160),
          });
        } else if (classification.kind === 'unsupported') {
          drafts.push({
            code: 'UNSUPPORTED_URL_SCHEME',
            category: 'link-writing',
            severity: 'rewrite',
            message: `${attribute.name} 使用不支持的 ${classification.scheme} 协议，不能作为公开成果链接。`,
            suggestion: '改为站内 HTTP 路径或本地相对路径；如为图片请放入 /images 并使用受控图版标记。',
            start: attribute.valueStart,
            end: attribute.valueEnd,
            token: attribute.value.slice(0, 120),
          });
        }
      }
    }

    if (insideMath) {
      drafts.push({
        code: 'MATH_NESTED_MARKUP',
        category: 'math-nested-markup',
        severity: tagHasEventHandler || tagHasBlockingUrl || tag.localName === 'script' ? 'reject' : 'rewrite',
        message: `数学标记内部嵌套了 <${tag.name}> 标记；HTML/外来元素不能成为公式根的 MathML 子树，会破坏分式与上下标归属。`,
        suggestion: `移除 <${tag.name}> 包裹，把结构改写成数学记号：上标用 ^{...}、下标用 _{...}、分式用 \\frac{分子}{分母}。`,
        start: tag.start,
        end: tag.end,
        token: tag.name,
      });
    }

    const isNamespacedGraphic =
      SVG_LOCAL_NAMES.has(tag.localName) ||
      MATHML_LOCAL_NAMES.has(tag.localName) ||
      FOREIGN_CONTENT_NAMES.has(tag.localName) ||
      tag.hasXmlns ||
      (tag.prefix.length > 0 && tag.prefix !== 'html');

    if (!insideMath && isNamespacedGraphic) {
      const blocking = tagHasEventHandler || tagHasBlockingUrl || tag.localName === 'script';
      drafts.push({
        code: tag.hasXmlns || tag.prefix || SVG_LOCAL_NAMES.has(tag.localName) ? 'FOREIGN_NAMESPACE_ELEMENT' : 'FOREIGN_CONTENT_ELEMENT',
        category: 'foreign-namespace-element',
        severity: blocking ? 'reject' : 'rewrite',
        message: `发现外来命名空间/内容元素 <${tag.name}>${tag.xmlnsValue ? `，命名空间为 ${tag.xmlnsValue}` : ''}；浏览器可能将其解释为图形控件或加载外部资源。`,
        suggestion: '删除原始外来标签，改用工程受控标记 [[svg:chart:图版编号|说明]] 或站内 /images 图版链接；命名空间由渲染器按 SVG/MathML 正确创建。',
        start: tag.start,
        end: tag.end,
        token: tag.raw.slice(0, 180),
      });
    } else if (!insideMath && !['a', 'p', 'br', 'strong', 'em', 'b', 'i', 'code', 'span'].includes(tag.localName)) {
      drafts.push({
        code: 'UNAPPROVED_RAW_ELEMENT',
        category: 'foreign-namespace-element',
        severity: tagHasEventHandler || tagHasBlockingUrl ? 'reject' : 'rewrite',
        message: `片段包含受控词表之外的原始元素 <${tag.name}>，其浏览器归属不能由图版说明语义保证。`,
        suggestion: '改用纯文本、空行分段、**强调**、`代码`、Markdown 站内链接或受控 [[svg:...]] 图版标记。',
        start: tag.start,
        end: tag.end,
        token: tag.raw.slice(0, 160),
      });
    }
  }

  for (const match of text.matchAll(MARKDOWN_LINK_SOURCE)) {
    const label = match[1] ?? '';
    const target = match[2] ?? '';
    const classification = classifyUrl(target);
    if (classification.kind === 'station' || classification.kind === 'relative' || classification.kind === 'local-http') continue;
    const linkOpen = match[0].indexOf('](');
    const targetStart = (match.index ?? 0) + (linkOpen >= 0 ? linkOpen + 2 : 0);
    drafts.push({
      code: classification.kind === 'dangerous' ? 'DANGEROUS_MARKDOWN_LINK' : classification.kind === 'external' ? 'EXTERNAL_MARKDOWN_LINK' : 'UNSUPPORTED_MARKDOWN_LINK',
      category: 'link-writing',
      severity: classification.kind === 'unsupported' ? 'rewrite' : 'reject',
      message: `Markdown 链接“${label}”的目标 ${target} 不是允许的站内图版/资料路径。`,
      suggestion: '将链接目标改为 /figures/<图版编号>、/images/<文件> 或 /questions/<编号> 形式；危险协议和站外主机不得保留。',
      start: targetStart,
      end: targetStart + target.length,
      token: target,
    });
  }

  const taggedUrlRanges = tags.flatMap((tag) => tag.attributes.map((attribute) => [attribute.valueStart, attribute.valueEnd] as const));
  const markdownUrlRanges = [...text.matchAll(MARKDOWN_LINK_SOURCE)].map((match) => {
    const target = match[2] ?? '';
    const targetStart = (match.index ?? 0) + match[0].indexOf('](') + 2;
    return [targetStart, targetStart + target.length] as const;
  });
  const protectedRanges = [...taggedUrlRanges, ...markdownUrlRanges];
  for (const match of text.matchAll(BARE_URL_SOURCE)) {
    const url = match[0].replace(/[),。；]+$/, '');
    const start = (match.index ?? 0) + (match[0].length - url.length);
    const end = start + url.length;
    const overlaps = protectedRanges.some(([rangeStart, rangeEnd]) => start < rangeEnd && end > rangeStart);
    if (overlaps) continue;
    drafts.push({
      code: 'BARE_EXTERNAL_URL',
      category: 'link-writing',
      severity: 'rewrite',
      message: `正文包含未包装的站外 URL ${url}；安全渲染会将其保留为文本，但合作机构应改成可核对的站内图版链接。`,
      suggestion: '把外部地址替换为本站图版路径，或在合作机构台账中登记为内部参考后移除。',
      start,
      end,
      token: url,
    });
  }

  return normalizeDrafts(text, drafts);
}

function normalizeDrafts(text: string, drafts: IssueDraft[]): AdjudicationIssue[] {
  const sorted = drafts.sort((left, right) => left.start - right.start || left.code.localeCompare(right.code));
  const seen = new Set<string>();
  const issues: AdjudicationIssue[] = [];
  for (const draft of sorted) {
    const key = `${draft.code}:${draft.start}:${draft.end}:${draft.category}`;
    if (seen.has(key)) continue;
    seen.add(key);
    issues.push({
      code: draft.code,
      category: draft.category,
      severity: draft.severity,
      message: draft.message,
      suggestion: draft.suggestion,
      location: makeLocation(text, draft.start, draft.end, draft.token),
      evidence: text.slice(Math.max(0, draft.start - 24), Math.min(text.length, draft.end + 24)),
    });
  }
  return issues;
}

export function adjudicateFragment(fragment: CaptionFragment): AdjudicationResult {
  const issues = scanFragment(fragment.text);
  const document = parseCaptionDocument(fragment.text);
  const verdict = issues.some((issue) => issue.severity === 'reject')
    ? 'reject'
    : issues.length > 0
      ? 'rewrite'
      : 'public';
  const fingerprint = stableFingerprint(`${fragment.id}\u0000${fragment.text}\u0000${verdict}\u0000${issues.map((issue) => issue.code).join(',')}`);
  return { id: fragment.id, verdict, issues, document, fingerprint };
}

export function verdictFromIssues(issues: AdjudicationIssue[]): AdjudicationResult['verdict'] {
  return issues.some((issue) => issue.severity === 'reject') ? 'reject' : issues.length > 0 ? 'rewrite' : 'public';
}
