// 独立对照实现（Node 侧）：
//  - 用与前端不同的正则边界扫描方式解析 CNML，产出“渲染后节点树”的规范对照；
//  - 计算规范可见文本投影；
//  - 对语料中的旧管线 legacy HTML 证据做独立缺陷检测与引用膨胀复现，
//    产出逐片段裁定，供 Playwright 验收与浏览器内 audit 结果交叉核对。
// 本文件不 import 任何 src/ 下的生产代码，保证对照独立性。

export const BODY_ROOT_CLASS = 'cn-body';

const BLOCK_TAGS = new Set(['p', 'h2', 'h3', 'div', 'li']);

function textNode(value) {
  return { type: 'text', value };
}

function element(tag, attrs, children) {
  const sortedAttrs = Object.entries(attrs)
    .filter(([, v]) => v !== undefined && v !== null)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return { type: 'element', tag, attrs: sortedAttrs, children: children ?? [] };
}

function attrMap(el) {
  return Object.fromEntries(el.attrs);
}

// ---- CNML 行内扫描（独立实现：统一 token 正则 + 间隙文本） ----

const TOKEN_RE = /\\(.)|(\[src:)([^\]]*)\]\(([^)\s]+)\)|(\[)([^\]]+)\]\(([^)\s]+)\)|\{\{ref:([A-Za-z0-9-]+)(?:\|([^}]*))?\}\}|\{\{edit:([A-Za-z0-9-]+)\}\}/g;

export function scanInline(text, editsById, fragmentsById) {
  const nodes = [];
  let last = 0;
  // 每次扫描使用独立的全局正则实例：编辑片段会递归调用本函数，
  // 共享 /g 正则的 lastIndex 会被递归重置并导致外层重复匹配。
  const tokenRe = new RegExp(TOKEN_RE.source, 'g');
  let match;
  const flushPlain = (end) => {
    if (end > last) nodes.push(textNode(text.slice(last, end)));
  };
  while ((match = tokenRe.exec(text)) !== null) {
    const [whole, escapeChar, srcPrefix, srcLabel, srcUrl, lb, linkLabel, linkUrl, refId, refLabel, editId] = match;
    if (escapeChar !== undefined) {
      flushPlain(match.index);
      nodes.push(textNode(escapeChar));
      last = match.index + whole.length;
      continue;
    }
    flushPlain(match.index);
    if (srcPrefix !== undefined) {
      nodes.push(element('a', {
        class: 'cn-src',
        href: srcUrl,
        target: '_blank',
        rel: 'noopener noreferrer',
      }, [
        element('span', { class: 'cn-badge' }, [textNode('来源')]),
        textNode(srcLabel),
      ]));
    } else if (lb !== undefined) {
      nodes.push(element('a', {
        class: 'cn-link',
        href: linkUrl,
        target: '_blank',
        rel: 'noopener noreferrer',
      }, [textNode(linkLabel)]));
    } else if (refId !== undefined) {
      const label = refLabel || refId;
      const missing = fragmentsById && !fragmentsById.has(refId);
      nodes.push(element('a', {
        class: missing ? 'cn-ref cn-ref-missing' : 'cn-ref',
        href: `#/review/${refId}`,
        'data-ref-id': refId,
      }, [textNode(`↗ ${label}`)]));
    } else if (editId !== undefined) {
      const edit = editsById?.get(editId);
      if (edit) {
        nodes.push(element('span', { 'data-edit-id': editId, class: 'cn-edit' }, [
          element('span', { class: 'cn-edit-badge' }, [textNode('内嵌编辑')]),
          element('span', { class: 'cn-edit-body' }, scanInline(edit.text, editsById, fragmentsById)),
        ]));
      } else {
        nodes.push(element('span', { 'data-edit-id': editId, class: 'cn-edit cn-edit-missing' }, [
          textNode(`［缺失编辑片段 ${editId}］`),
        ]));
      }
    }
    last = tokenRe.lastIndex;
  }
  if (last < text.length) nodes.push(textNode(text.slice(last)));
  return nodes;
}

// 解析整条片段正文为规范根树（与浏览器渲染 DOM 序列化同构）。
export function expectedFragmentTree(fragment, corpus) {
  const editsById = corpus.editsById ?? new Map(corpus.edits.map((e) => [e.id, e]));
  const fragmentsById = corpus.fragmentsById ?? new Map(corpus.fragments.map((f) => [f.id, f]));
  const lines = fragment.body.split('\n');
  const blocks = lines.map((line) => {
    if (line.startsWith('# ')) {
      return element('h2', { class: 'cn-heading' }, scanInline(line.slice(2), editsById, fragmentsById));
    }
    return element('p', { class: 'cn-p' }, scanInline(line, editsById, fragmentsById));
  });
  return element('div', { class: BODY_ROOT_CLASS }, blocks);
}

// 可见文本投影：块级元素后补换行，末尾块分隔符裁剪（浏览器侧使用同一规则遍历真实 DOM）。
export function projectVisible(root) {
  let out = '';
  const walk = (node) => {
    if (node.type === 'text') {
      out += node.value;
      return;
    }
    if (node.tag === 'br') {
      out += '\n';
      return;
    }
    for (const child of node.children) walk(child);
    if (BLOCK_TAGS.has(node.tag)) out += '\n';
  };
  walk(root);
  return out.replace(/\n+$/, '');
}

// ---- 引用膨胀复现（旧管线递归内联策略，与前端 audit 同算法、独立实现） ----

const REF_TOKEN_RE = /\{\{ref:([A-Za-z0-9-]+)(?:\|([^}]*))?\}\}/g;

export function referenceDepthSeries(body, fragmentsById, rounds = 8) {
  const bytes = (s) => Buffer.byteLength(s, 'utf8');
  const expandToDepth = (text, depth, guard) => {
    return text.replace(REF_TOKEN_RE, (whole, id) => {
      const target = fragmentsById.get(id);
      if (depth <= 0 || !target || guard.has(id)) return whole;
      const nextGuard = new Set(guard);
      nextGuard.add(id);
      const inner = expandToDepth(target.body, depth - 1, nextGuard);
      return `〈ref:${id}〉${inner}〈/ref:${id}〉`;
    });
  };
  const series = [bytes(body)];
  for (let depth = 1; depth <= rounds; depth += 1) {
    series.push(bytes(expandToDepth(body, depth, new Set())));
  }
  const first = series[0];
  const last = series[series.length - 1];
  const growthPct = ((last - first) / first) * 100;
  let crossedRound = null;
  for (let r = 1; r < series.length; r += 1) {
    if (((series[r] - first) / first) * 100 > 2) {
      crossedRound = r;
      break;
    }
  }
  return { series, growthPct, crossedRound };
}

// 收集正文内引用/来源 token 的位置（块索引 + 行内起止）。
export function collectTokenPositions(body) {
  const positions = { refs: [], sourceLinks: [] };
  const lines = body.split('\n');
  let absolute = 0;
  lines.forEach((line, block) => {
    const refRe = /\{\{ref:([A-Za-z0-9-]+)(?:\|[^}]*)?\}\}/g;
    let m;
    while ((m = refRe.exec(line)) !== null) {
      positions.refs.push({ block, start: m.index, end: m.index + m[0].length, absoluteStart: absolute + m.index, id: m[1] });
    }
    const srcRe = /\[src:([^\]]+)\]\(([^)\s]+)\)/g;
    while ((m = srcRe.exec(line)) !== null) {
      positions.sourceLinks.push({ block, start: m.index, end: m.index + m[0].length, absoluteStart: absolute + m.index, label: m[1], url: m[2] });
    }
    absolute += line.length + 1;
  });
  return positions;
}

// ---- 极简旧管线 HTML 解析器（独立于浏览器 DOMParser） ----

export function parseLegacyHtml(html) {
  const root = { type: 'element', tag: '#root', attrs: [], children: [], parent: null };
  const stack = [root];
  let i = 0;
  const pushText = (value) => {
    if (!value) return;
    const top = stack[stack.length - 1];
    const lastChild = top.children[top.children.length - 1];
    if (lastChild && lastChild.type === 'text') lastChild.value += value;
    else top.children.push({ type: 'text', value });
  };
  while (i < html.length) {
    if (html[i] === '<') {
      if (html.startsWith('<!--', i)) {
        const end = html.indexOf('-->', i + 4);
        i = end === -1 ? html.length : end + 3;
        continue;
      }
      const close = html[i + 1] === '/';
      const tagEnd = html.indexOf('>', i);
      if (tagEnd === -1) break;
      let tagContent = html.slice(i + (close ? 2 : 1), tagEnd);
      const selfClosing = tagContent.endsWith('/');
      if (selfClosing) tagContent = tagContent.slice(0, -1);
      const spaceMatch = tagContent.search(/\s/);
      const tag = (spaceMatch === -1 ? tagContent : tagContent.slice(0, spaceMatch)).toLowerCase();
      const attrText = spaceMatch === -1 ? '' : tagContent.slice(spaceMatch + 1);
      if (close) {
        for (let s = stack.length - 1; s > 0; s -= 1) {
          if (stack[s].tag === tag) {
            stack.length = s;
            break;
          }
        }
        i = tagEnd + 1;
        continue;
      }
      const attrs = [];
      const attrRe = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)(?:\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
      let am;
      while ((am = attrRe.exec(attrText)) !== null) {
        attrs.push([am[1], am[3] ?? am[4] ?? am[5] ?? '']);
      }
      const node = { type: 'element', tag, attrs, children: [], parent: stack[stack.length - 1] };
      stack[stack.length - 1].children.push(node);
      if (!selfClosing && !['br', 'img', 'hr', 'input', 'meta', 'link'].includes(tag)) {
        stack.push(node);
      }
      i = tagEnd + 1;
    } else {
      const next = html.indexOf('<', i);
      const chunk = next === -1 ? html.slice(i) : html.slice(i, next);
      pushText(chunk);
      i = next === -1 ? html.length : next;
    }
  }
  return root;
}

function* walkElements(node, path = []) {
  if (node.type === 'element') {
    const siblings = node.parent ? node.parent.children.filter((c) => c.type === 'element' && c.tag === node.tag) : [];
    const sameTagIndex = siblings.indexOf(node);
    const currentPath = [...path, `${node.tag}:nth(${sameTagIndex + 1})`];
    yield { node, path: currentPath.join('>') };
    for (const child of node.children) yield* walkElements(child, currentPath);
  } else if (node.children) {
    for (const child of node.children) yield* walkElements(child, path);
  }
}

function* walkText(node, parentPath = '') {
  if (node.type === 'text') {
    yield { value: node.value, path: parentPath };
  } else if (node.type === 'element') {
    for (const child of node.children) yield* walkText(child, `${parentPath}>${node.tag}`);
  }
}

const LEGACY_KNOWN_ATTRS = new Set([
  'class', 'href', 'target', 'rel', 'id',
  'data-gsb-export', 'data-gsb-body', 'data-ref', 'data-edit', 'data-tray',
]);

export function auditLegacyFragment(fragment, corpus) {
  const reasons = [];
  if (!fragment.legacy) return reasons;
  const tree = parseLegacyHtml(fragment.legacy.payload);

  const newlineLocations = [];
  for (const { value, path } of walkText(tree)) {
    if (value.includes('\n')) {
      const idx = value.indexOf('\n');
      newlineLocations.push({ path, newlineIndex: idx, snippet: JSON.stringify(value.slice(0, 24)) });
    }
  }
  if (newlineLocations.length > 0) {
    reasons.push({
      code: 'UNEXPECTED_NEWLINE',
      category: 'node-completed',
      message: `旧管线序列化产物中出现 ${newlineLocations.length} 处作者未输入的换行文本节点`,
      positions: newlineLocations.slice(0, 12),
      measured: { newlineTextNodes: newlineLocations.length },
    });
  }

  const attrLocations = [];
  for (const { node, path } of walkElements(tree)) {
    for (const [name, value] of node.attrs) {
      if (!LEGACY_KNOWN_ATTRS.has(name)) {
        attrLocations.push({ path, attr: name, value: value.slice(0, 48) });
      }
    }
  }
  if (attrLocations.length > 0) {
    reasons.push({
      code: 'ATTRIBUTE_ADDED',
      category: 'attribute-added',
      message: `旧管线产物携带 ${attrLocations.length} 个非作者属性（疑似追踪/模块映射字段）`,
      positions: attrLocations.slice(0, 12),
      measured: { addedAttributes: attrLocations.length },
    });
  }

  const tokenPos = collectTokenPositions(fragment.body);
  const allElements = [...walkElements(tree)];
  const bodyRoot = allElements.find(({ node }) => Object.fromEntries(node.attrs)['data-gsb-body'] !== undefined)?.node;
  const movedLocations = [];
  for (const src of tokenPos.sourceLinks) {
    const matches = allElements.filter(({ node }) => node.tag === 'a' && Object.fromEntries(node.attrs).href === src.url);
    for (const { node, path } of matches) {
      let insideBody = false;
      let cur = node;
      while (cur) {
        if (cur === bodyRoot) { insideBody = true; break; }
        cur = cur.parent;
      }
      if (!insideBody) {
        movedLocations.push({
          canonical: { block: src.block, start: src.start, end: src.end, label: src.label },
          legacyPath: path,
          url: src.url,
        });
      }
    }
  }
  if (movedLocations.length > 0) {
    reasons.push({
      code: 'SOURCE_LINK_MOVED',
      category: 'source-link-moved',
      message: '来源链接被旧管线移出正文节点树，落到正文之外的来源托盘',
      positions: movedLocations,
      measured: { movedSourceLinks: movedLocations.length },
    });
  }

  const fragmentsById = corpus.fragmentsById ?? new Map(corpus.fragments.map((f) => [f.id, f]));
  const amp = referenceDepthSeries(fragment.body, fragmentsById, 8);
  if (amp.growthPct > 2) {
    reasons.push({
      code: 'REFERENCE_BLOAT',
      category: 'reference-bloat',
      message: `随引用轮次增加，旧内联策略下单条片段再序列化字节增幅 ${amp.growthPct.toFixed(1)}%，超过 2% 阈值（第 ${amp.crossedRound} 轮越限）`,
      positions: tokenPos.refs.slice(0, 12).map((r) => ({ block: r.block, start: r.start, end: r.end, refId: r.id })),
      measured: {
        growthPct: Number(amp.growthPct.toFixed(2)),
        crossedRound: amp.crossedRound,
        seriesBytes: amp.series,
      },
    });
  }

  return reasons;
}

export function oracleVerdictMap(corpus) {
  const map = {};
  for (const fragment of corpus.fragments) {
    const reasons = auditLegacyFragment(fragment, corpus);
    map[fragment.id] = {
      id: fragment.id,
      decision: reasons.length > 0 ? 'return' : 'publish',
      codes: reasons.map((r) => r.code).sort(),
      categories: reasons.map((r) => r.category).sort(),
      reasons,
    };
  }
  return map;
}
