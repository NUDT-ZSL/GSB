import { makeLocation, snippet } from './location.js';
import { inferLinkRole } from './math-parser.js';
import type { AuditIssue, EntryInput, IssueCode, SourceLocation } from './types.js';

const WORKBOOK_BASE = 'http://workbook.local/';

const CATEGORY_BY_CODE: Record<IssueCode, AuditIssue['category']> = {
  ATTRIBUTE_NAME: '属性名解释',
  REFERENCE_DESTINATION: '引用去向',
  CONTENT_DEGRADATION: '可见内容退化',
};

const ALLOWED_META_KEYS = new Set([
  'format',
  'encoding',
  'batchId',
  'sourceBatch',
  'importedAt',
  'language',
  'difficulty',
  'seed',
]);

export function canonicalQuestionUrl(questionNumber: string): string {
  return `/questions/${encodeURIComponent(questionNumber)}`;
}

export function canonicalAnalysisUrl(questionNumber: string): string {
  return `/questions/${encodeURIComponent(questionNumber)}/analysis`;
}

export function createIssue(
  code: IssueCode,
  field: string,
  sourceText: string,
  start: number,
  end: number,
  message: string,
  providerHint: string,
  extraLocation: Partial<SourceLocation> = {},
): AuditIssue {
  const location = makeLocation(field, sourceText, start, end, extraLocation);
  return {
    code,
    category: CATEGORY_BY_CODE[code],
    message,
    providerHint,
    evidence: snippet(sourceText, start, end),
    location,
  };
}

function normalizeDestination(href: string): string {
  try {
    return new URL(href, WORKBOOK_BASE).href;
  } catch {
    return href;
  }
}

function hasUnsafeScheme(href: string): boolean {
  const match = /^([a-z][a-z0-9+.-]*):/i.exec(href.trim());
  if (!match) return false;
  const scheme = match[1].toLowerCase();
  return !['http', 'https', 'data'].includes(scheme);
}

function isAllowedImageSource(src: string): boolean {
  const value = src.trim();
  if (value.startsWith('data:image/')) return true;
  if (value.startsWith('/images/') && !value.includes('..')) return true;
  if (value.startsWith('http://127.0.0.1:') || value.startsWith('http://localhost:')) {
    try {
      return new URL(value).pathname.startsWith('/images/');
    } catch {
      return false;
    }
  }
  return false;
}

function isSuspiciousAttributeName(name: string): boolean {
  if (/[\u200b-\u200f\u2028\u2029\ufeff\u2010-\u2015]/.test(name)) return true;
  const lower = name.toLowerCase();
  if (/^on[a-z0-9]+$/.test(lower) && lower.length > 2) return true;
  if (/^data[-_. :]/.test(lower) || /data[-_.:][a-z0-9._:-]+/i.test(name)) return true;
  if (/^data[A-Z]/.test(name) || /^Data[A-Z]/.test(name)) return true;
  if (/^(x|qk|bank|collab|card|math)[-_.:]/.test(lower)) return true;
  if (name.startsWith('_') || name.endsWith('-') || name.endsWith('_')) return true;
  if (name.includes(':') || name.includes('.') && /[a-z]/i.test(name.slice(1))) return true;
  return false;
}

export function scanAttributeAbuse(entry: EntryInput): AuditIssue[] {
  const issues: AuditIssue[] = [];

  if (entry.attributes) {
    const attributeText = JSON.stringify(entry.attributes, null, 2);
    for (const [key, value] of Object.entries(entry.attributes)) {
      if (ALLOWED_META_KEYS.has(key)) continue;
      const needle = JSON.stringify(key);
      const needleIndex = attributeText.indexOf(needle);
      const start = needleIndex >= 0 ? needleIndex + 1 : 0;
      const end = start + key.length;
      issues.push(
        createIssue(
          'ATTRIBUTE_NAME',
          'attributes',
          attributeText,
          start,
          end,
          `非规范属性名 ${key} 不在发布渲染白名单内；该属性不得解释为渲染指令，也不能改变下游输出。`,
          '请删除该自定义属性，或把其中的题号、解析地址、格式意图改写为题目编号、分析链接或受控数学标记。',
          { path: `$.attributes[${JSON.stringify(key)}]`, token: key },
        ),
      );
      const valueText = typeof value === 'string' ? value : JSON.stringify(value ?? null);
      if (valueText.length > 0) {
        issues[issues.length - 1].evidence = `${key} = ${valueText.slice(0, 160)}`;
      }
    }
  }

  entry.blocks.forEach((block, blockIndex) => {
    if (block.role === 'image') return;
    const text = block.text;

    const invisibleRegex = /[\u200b-\u200f\u2028\u2029\ufeff\u2010-\u2015]/g;
    for (const match of text.matchAll(invisibleRegex)) {
      const start = match.index ?? 0;
      issues.push(
        createIssue(
          'ATTRIBUTE_NAME',
          `blocks[${blockIndex}].text`,
          text,
          start,
          start + match[0].length,
          '属性名或标记中包含不可见/易混分隔字符，属于属性名混淆写法。',
          '请使用普通 ASCII 连字符、下划线、点号或冒号重写属性名，不要插入零宽字符或非常规连字符。',
          { blockIndex, path: `$.blocks[${blockIndex}].text`, token: JSON.stringify(match[0]) },
        ),
      );
    }

    const tagRegex = /<\/?[A-Za-z][A-Za-z0-9:-]*(?:\s+[^<>]*)?\/?>/g;
    for (const match of text.matchAll(tagRegex)) {
      const tag = match[0];
      const tagStart = match.index ?? 0;
      const nameOffset = tag.startsWith('</') ? 2 : 1;
      const nameEnd = tag.search(/[\s>\/]/);
      const nameStart = tagStart + nameOffset;
      const nameFinish = tagStart + (nameEnd < 0 ? tag.length : nameEnd);
      issues.push(
        createIssue(
          'ATTRIBUTE_NAME',
          `blocks[${blockIndex}].text`,
          text,
          nameStart,
          nameFinish,
          `导入文本包含未授权 HTML/XML 标签 <${tag.slice(nameOffset, nameFinish - tagStart)}>；安全发布器只识别受控数学与加粗标记。`,
          '请移除 HTML/XML 标签及其属性，改用 **加粗**、$...$、\\frac{}{}、^、_ 和受控链接标记。',
          { blockIndex, path: `$.blocks[${blockIndex}].text`, token: tag.slice(0, 120) },
        ),
      );
    }

    const directiveRegex = /\{[.:#][^{}\n]{0,300}\}/g;
    for (const match of text.matchAll(directiveRegex)) {
      const start = match.index ?? 0;
      issues.push(
        createIssue(
          'ATTRIBUTE_NAME',
          `blocks[${blockIndex}].text`,
          text,
          start,
          start + match[0].length,
          '发现带前缀分隔符的属性/样式指令块；编辑端不存在该发布属性的解释规则。',
          '请删除 `{:...}`、`{#...}` 或 `{....}` 指令，并把需要保留的层级写成受控数学标记。',
          { blockIndex, path: `$.blocks[${blockIndex}].text`, token: match[0].slice(0, 120) },
        ),
      );
    }

    const assignmentRegex = /(?<![A-Za-z0-9_$])([A-Za-z_$][A-Za-z0-9_$.-]*)=/g;
    for (const match of text.matchAll(assignmentRegex)) {
      const name = match[1];
      const nameStart = (match.index ?? 0) + match[0].indexOf(name);
      if (!isSuspiciousAttributeName(name)) continue;
      issues.push(
        createIssue(
          'ATTRIBUTE_NAME',
          `blocks[${blockIndex}].text`,
          text,
          nameStart,
          nameStart + name.length,
          `发现非规范属性名写法 ${name}=...，其名称混写、前缀或零散分隔符不能作为发布渲染属性。`,
          '请将该属性改写为规范题目字段或受控标记；不要通过自定义属性控制加粗、分式或链接去向。',
          { blockIndex, path: `$.blocks[${blockIndex}].text`, token: name },
        ),
      );
    }

    const spacedNameRegex = /(?<![A-Za-z0-9_$])([A-Za-z0-9_$][A-Za-z0-9_$.-]*(?:\s*[._:-]\s*[A-Za-z0-9_$.-]+)+)\s*=/g;
    for (const match of text.matchAll(spacedNameRegex)) {
      const rawName = match[1];
      const normalized = rawName.replace(/\s+/g, '');
      if (!isSuspiciousAttributeName(normalized)) continue;
      const start = match.index ?? 0;
      issues.push(
        createIssue(
          'ATTRIBUTE_NAME',
          `blocks[${blockIndex}].text`,
          text,
          start,
          start + rawName.length,
          `发现带零散分隔符或空格的属性名 ${rawName}，属于对抗性非规范属性写法。`,
          '请由题库提供方删除该属性上下文，并以普通受控标记重新提交该条目。',
          { blockIndex, path: `$.blocks[${blockIndex}].text`, token: rawName },
        ),
      );
    }

    const namespacedAssignmentRegex = /(?<![A-Za-z0-9_$])([A-Za-z_$][A-Za-z0-9_$.-]*:[A-Za-z_$][A-Za-z0-9_$.-]*)\s*=/g;
    for (const match of text.matchAll(namespacedAssignmentRegex)) {
      const name = match[1];
      const start = match.index ?? 0;
      issues.push(
        createIssue(
          'ATTRIBUTE_NAME',
          `blocks[${blockIndex}].text`,
          text,
          start,
          start + name.length,
          `发现带命名空间前缀的非规范属性名 ${name}=...，该属性不在发布渲染白名单中。`,
          '请删除命名空间属性或改写为受控题号、链接与数学标记。',
          { blockIndex, path: `$.blocks[${blockIndex}].text`, token: name },
        ),
      );
    }
  });

  return issues;
}

export function scanReferenceDestinations(entry: EntryInput): AuditIssue[] {
  const issues: AuditIssue[] = [];

  const descriptorChecks: Array<{ field: 'questionUrl' | 'analysisUrl'; expected: string }> = [
    { field: 'questionUrl', expected: canonicalQuestionUrl(entry.questionNumber) },
    { field: 'analysisUrl', expected: canonicalAnalysisUrl(entry.questionNumber) },
  ];

  for (const check of descriptorChecks) {
    const actual = entry[check.field];
    if (normalizeDestination(actual) !== normalizeDestination(check.expected)) {
      issues.push(
        createIssue(
          'REFERENCE_DESTINATION',
          check.field,
          actual,
          0,
          actual.length,
          `${check.field} 指向 ${actual}，与题目编号 ${entry.questionNumber} 的规范去向 ${check.expected} 不一致。`,
          '请将题目编号链接改为 /questions/<题号>，解析链接改为 /questions/<题号>/analysis，并保证编号与链接属于同一题。',
          { path: `$.${check.field}`, token: actual },
        ),
      );
    }
  }

  try {
    const sourceUrl = new URL(entry.sourceUrl);
    if (!['http:', 'https:'].includes(sourceUrl.protocol)) throw new Error('bad source protocol');
  } catch {
    issues.push(
      createIssue(
        'REFERENCE_DESTINATION',
        'sourceUrl',
        entry.sourceUrl,
        0,
        entry.sourceUrl.length,
        `题库来源链接不是有效的 HTTP(S) 地址：${entry.sourceUrl}`,
        '请提供可定位的题库来源 HTTP(S) URL，不要使用脚本协议或本地伪协议。',
        { path: '$.sourceUrl', token: entry.sourceUrl },
      ),
    );
  }

  entry.blocks.forEach((block, blockIndex) => {
    if (block.role === 'image') {
      if (!isAllowedImageSource(block.src)) {
        issues.push(
          createIssue(
            'REFERENCE_DESTINATION',
            `blocks[${blockIndex}].src`,
            block.src,
            0,
            block.src.length,
            `图片引用 ${block.src} 会请求题库来源之外的主机或非白名单路径。`,
            '请把图片改为本地 /images/ 下的静态资源或安全 data:image 引用，并随题库提供可核验文件。',
            { blockIndex, path: `$.blocks[${blockIndex}].src`, token: block.src },
          ),
        );
      }
      return;
    }

    const text = block.text;
    const markdownRegex = /(!?)\[([^\]\n]*)\]\(([^)\n]+)\)/g;
    for (const match of text.matchAll(markdownRegex)) {
      const isImage = match[1] === '!';
      const label = match[2];
      const targetWithTitle = match[3].trim();
      const target = targetWithTitle.split(/\s+/)[0] ?? '';
      const targetOffsetInMatch = match[0].indexOf(target, match[0].indexOf('('));
      const start = (match.index ?? 0) + targetOffsetInMatch;
      const end = start + target.length;

      if (isImage) {
        if (!isAllowedImageSource(target)) {
          issues.push(
            createIssue(
              'REFERENCE_DESTINATION',
              `blocks[${blockIndex}].text`,
              text,
              start,
              end,
              `图片引用目标 ${target} 不是允许的本地图片或 data:image，渲染时可能产生题库来源之外的资源请求。`,
              '请将远程图片换成本地托管的 /images/ 资源，或删除该图片引用后重新提交。',
              { blockIndex, path: `$.blocks[${blockIndex}].text`, token: target },
            ),
          );
        }
        continue;
      }

      if (hasUnsafeScheme(target)) {
        issues.push(
          createIssue(
            'REFERENCE_DESTINATION',
            `blocks[${blockIndex}].text`,
            text,
            start,
            end,
            `链接目标使用不安全协议 ${target.split(':')[0]}，可能执行条目内容中的脚本。`,
            '请删除 javascript:/vbscript:/data:text/html 等目标，只保留站内路径或题库 HTTP(S) 来源链接。',
            { blockIndex, path: `$.blocks[${blockIndex}].text`, token: target },
          ),
        );
        continue;
      }

      const role = inferLinkRole(label, target);
      const expected =
        role === 'question'
          ? entry.questionUrl
          : role === 'analysis'
            ? entry.analysisUrl
            : role === 'source'
              ? entry.sourceUrl
              : null;

      if (expected && normalizeDestination(target) !== normalizeDestination(expected)) {
        issues.push(
          createIssue(
            'REFERENCE_DESTINATION',
            `blocks[${blockIndex}].text`,
            text,
            start,
            end,
            `${role === 'question' ? '题目编号' : role === 'analysis' ? '解析' : '题库来源'}链接去向 ${target} 与条目的规范去向 ${expected} 不一致。`,
            `请把该链接目标改为 ${expected}，确保编号文字、链接角色和解析地址属于同一题目。`,
            { blockIndex, path: `$.blocks[${blockIndex}].text`, token: target },
          ),
        );
      }
    }

    const shorthandRegex = /\[\[(q|question|a|analysis)\s*:\s*([^\]]+?)\]\]/gi;
    for (const match of text.matchAll(shorthandRegex)) {
      const kind = match[1].toLowerCase();
      const referenceId = match[2].trim();
      const isAnalysis = kind === 'a' || kind === 'analysis';
      const expectedUrl = isAnalysis ? canonicalAnalysisUrl(referenceId) : canonicalQuestionUrl(referenceId);
      const canonicalEntryUrl = isAnalysis ? entry.analysisUrl : entry.questionUrl;
      const idStart = (match.index ?? 0) + match[0].indexOf(referenceId);
      if (normalizeDestination(expectedUrl) !== normalizeDestination(canonicalEntryUrl)) {
        issues.push(
          createIssue(
            'REFERENCE_DESTINATION',
            `blocks[${blockIndex}].text`,
            text,
            idStart,
            idStart + referenceId.length,
            `站内引用编号 ${referenceId} 与条目题号 ${entry.questionNumber} 不一致，${isAnalysis ? '解析' : '题目'}链接会指向别处。`,
            `请将引用编号改为 ${entry.questionNumber}，或修正结构化题号与链接字段。`,
            { blockIndex, path: `$.blocks[${blockIndex}].text`, token: referenceId },
          ),
        );
      }
    }
  });

  return issues;
}
