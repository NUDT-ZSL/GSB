// src/core/types.ts
var CARRIER_IDS = [
  "note-editor",
  "description-attribute",
  "announcement-preview"
];
var CARRIER_LABELS = {
  "note-editor": "\u5907\u6CE8\u7F16\u8F91\u533A",
  "description-attribute": "\u8BF4\u660E\u5C5E\u6027\u627F\u8F7D\u4F4D\u7F6E",
  "announcement-preview": "\u5BF9\u5916\u516C\u544A\u9884\u89C8\u4F4D\u7F6E"
};

// src/core/encoding.ts
var ENTITY_MAP = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: "\xA0",
  copy: "\xA9",
  reg: "\xAE",
  hellip: "\u2026",
  mdash: "\u2014",
  ndash: "\u2013"
};
function decodeHtmlEntities(input) {
  return input.replace(/&#x([0-9a-fA-F]+);?/g, (match, hex) => {
    try {
      return String.fromCodePoint(Number.parseInt(hex, 16));
    } catch {
      return match;
    }
  }).replace(/&#(\d+);?/g, (match, dec) => {
    try {
      return String.fromCodePoint(Number.parseInt(dec, 10));
    } catch {
      return match;
    }
  }).replace(/&([a-zA-Z]+);?/g, (match, name) => {
    const mapped = ENTITY_MAP[name.toLowerCase()];
    return mapped === void 0 ? match : mapped;
  });
}
function unwrapEncoding(raw, maxRounds = 12) {
  let current = raw;
  let rounds = 0;
  for (let round = 0; round < maxRounds; round += 1) {
    let next = decodeHtmlEntities(current);
    try {
      const decoded = decodeURIComponent(next);
      if (decoded !== next) next = decoded;
    } catch {
    }
    if (next === current) break;
    current = next;
    rounds += 1;
  }
  return { value: current.trim(), rounds };
}
function collapseWhitespace(input) {
  return input.replace(/\s+/g, " ").trim();
}
function normalizeLineEndings(input) {
  return input.replace(/\r\n?/g, "\n");
}
function stableHash(input) {
  let hash = 2166136261;
  for (let index = 0; index < input.length; index += 1) {
    hash ^= input.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}

// src/core/html-parser.ts
var VOID_TAGS = /* @__PURE__ */ new Set([
  "br",
  "img",
  "hr",
  "input",
  "meta",
  "link",
  "area",
  "base",
  "col",
  "embed",
  "source",
  "track",
  "wbr"
]);
var RAWTEXT_TAGS = /* @__PURE__ */ new Set(["script", "style", "noscript", "template"]);
var BLOCK_TAGS = /* @__PURE__ */ new Set([
  "p",
  "div",
  "br",
  "li",
  "ul",
  "ol",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "section",
  "article",
  "header",
  "footer",
  "blockquote",
  "tr",
  "table",
  "hr",
  "pre",
  "fieldset"
]);
function decodeAttr(value) {
  return decodeHtmlEntities(value).replace(/\u00a0/g, " ");
}
function parseAttributes(raw) {
  const attrs = {};
  const pattern = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
  let match;
  while ((match = pattern.exec(raw)) !== null) {
    const name = match[1].toLowerCase();
    const value = match[2] ?? match[3] ?? match[4] ?? "";
    attrs[name] = decodeAttr(value);
  }
  return attrs;
}
function parseHtmlFragment(html) {
  const root = { type: "element", tag: "#root", attrs: {}, children: [], depth: 0 };
  const stack = [root];
  let index = 0;
  let maxDepth = 0;
  const currentParent = () => stack[stack.length - 1] ?? root;
  const pushText = (value) => {
    if (value.length === 0) return;
    const parent = currentParent();
    const last = parent.children[parent.children.length - 1];
    if (last && last.type === "text") {
      last.value += value;
    } else {
      parent.children.push({ type: "text", value });
    }
  };
  while (index < html.length) {
    const nextTag = html.indexOf("<", index);
    if (nextTag === -1) {
      pushText(html.slice(index));
      break;
    }
    if (nextTag > index) pushText(html.slice(index, nextTag));
    if (html.startsWith("<!--", nextTag)) {
      const end = html.indexOf("-->", nextTag + 4);
      index = end === -1 ? html.length : end + 3;
      continue;
    }
    if (html.startsWith("<!", nextTag) || html.startsWith("<?", nextTag)) {
      const end = html.indexOf(">", nextTag);
      index = end === -1 ? html.length : end + 1;
      continue;
    }
    const tagEnd = html.indexOf(">", nextTag);
    if (tagEnd === -1) {
      pushText(html.slice(nextTag));
      break;
    }
    let tagSource = html.slice(nextTag + 1, tagEnd);
    const selfClosing = tagSource.endsWith("/");
    if (selfClosing) tagSource = tagSource.slice(0, -1);
    const trimmedSource = tagSource.trimStart();
    const closingMatch = /^\/\s*([a-zA-Z][-a-zA-Z0-9]*)/.exec(trimmedSource);
    if (closingMatch) {
      const closingName = closingMatch[1].toLowerCase();
      index = tagEnd + 1;
      for (let depth = stack.length - 1; depth >= 1; depth -= 1) {
        if (stack[depth].tag === closingName) {
          stack.length = depth;
          break;
        }
      }
      continue;
    }
    const nameMatch = /^([a-zA-Z][-a-zA-Z0-9]*)/.exec(tagSource);
    if (!nameMatch) {
      pushText(html.slice(nextTag, tagEnd + 1));
      index = tagEnd + 1;
      continue;
    }
    const tagName = nameMatch[1].toLowerCase();
    const attrSource = tagSource.slice(nameMatch[0].length);
    const attrs = parseAttributes(attrSource);
    index = tagEnd + 1;
    const element = {
      type: "element",
      tag: tagName,
      attrs,
      children: [],
      depth: stack.length
    };
    maxDepth = Math.max(maxDepth, element.depth);
    currentParent().children.push(element);
    if (RAWTEXT_TAGS.has(tagName)) {
      const closePattern = new RegExp(`</${tagName}[^>]*>`, "i");
      const rest = html.slice(index);
      const closeMatch = closePattern.exec(rest);
      if (closeMatch && closeMatch.index !== void 0) {
        index += closeMatch.index + closeMatch[0].length;
      } else {
        index = html.length;
      }
      continue;
    }
    if (!VOID_TAGS.has(tagName) && !selfClosing) {
      stack.push(element);
    }
  }
  return { nodes: root.children, maxDepth };
}
function walkNodes(nodes, visit, parent = null) {
  for (const node of nodes) {
    visit(node, parent);
    if (node.type === "element") walkNodes(node.children, visit, node);
  }
}
function htmlToText(nodes) {
  let output = "";
  const append = (value) => {
    output += value;
  };
  const render = (list) => {
    for (const node of list) {
      if (node.type === "text") {
        append(node.value);
        continue;
      }
      const isBlock = BLOCK_TAGS.has(node.tag);
      if (node.tag === "br") append("\n");
      if (isBlock && output.length > 0 && !output.endsWith("\n")) append("\n");
      if (node.tag === "li") append("\xB7 ");
      render(node.children);
      if (isBlock) append("\n");
    }
  };
  render(nodes);
  return output.replace(/ /g, " ").replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
}
function escapeHtml(value) {
  return value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

// src/core/fields.ts
var LOCATION_PATTERN = /(?:部位编号|位置编号|点位编号|设施编号|编号)\s*[:：]\s*([A-Za-z0-9][A-Za-z0-9]*(?:-[A-Za-z0-9]+){1,3})/g;
var SLOT_PATTERN = /(?:预约时段|预约时间|上门时段|上门时间|约定时段|服务时段|时段)\s*[:：]\s*(\d{4}\s*[-/年]\s*\d{1,2}\s*[-/月]\s*\d{1,2}\s*日?\s*\d{1,2}\s*[:：]\s*\d{2}\s*(?:\s*[-~～至到]\s*\d{1,2}\s*[:：]\s*\d{2})?)/g;
var DESCRIPTION_PATTERN = /(?:故障描述|故障情况|故障现象|故障内容|问题描述|报修内容|故障|问题)\s*[:：]\s*([^\n\r；;]+)/g;
function extractAll(pattern, text) {
  const flags = pattern.flags.includes("g") ? pattern.flags : `${pattern.flags}g`;
  const re = new RegExp(pattern.source, flags);
  const values = [];
  let match;
  while ((match = re.exec(text)) !== null) {
    const value = collapseWhitespace(match[1] ?? "").replace(/[。.\s]+$/, "");
    if (value && !values.includes(value)) values.push(value);
  }
  return values;
}
function normalizeSlot(value) {
  return collapseWhitespace(value).replace(/年/g, "-").replace(/月/g, "-").replace(/日/g, "").replace(/\s+/g, " ").replace(/(\d{4})-(\d{1,2})-(\d{1,2})/, (_, y, m, d) => `${y}-${m.padStart(2, "0")}-${d.padStart(2, "0")}`).replace(/(\d{1,2}):(\d{2})/g, (_, h, min) => `${h.padStart(2, "0")}:${min}`).replace(/\s*[-~～至到]\s*/g, "-");
}
function extractFields(text) {
  const compact = collapseWhitespace(text);
  const rawCodes = extractAll(LOCATION_PATTERN, text);
  const rawSlots = extractAll(SLOT_PATTERN, text).map(normalizeSlot);
  const descriptions = extractAll(DESCRIPTION_PATTERN, text).map((item) => collapseWhitespace(item).replace(/[，,。；;]+$/, ""));
  const locationCodes = [...new Set(rawCodes)];
  const slots = [...new Set(rawSlots)];
  return {
    description: descriptions[0] ?? "",
    locationCode: locationCodes[0] ?? "",
    appointmentSlot: slots[0] ?? "",
    allLocationCodes: locationCodes,
    allSlots: slots,
    allDescriptions: descriptions
  };
}

// src/core/links.ts
var URL_TOKEN_SCAN = /https?[A-Za-z0-9%:/.?=&_~#+\-!*'()]{4,}/gi;
function findTextUrlTokens(content) {
  const tokens = [];
  const seen = /* @__PURE__ */ new Set();
  const candidates = content.match(URL_TOKEN_SCAN) ?? [];
  for (const candidate of candidates) {
    const unwrapped = unwrapEncoding(candidate).value;
    if (!/^https?:\/\//i.test(unwrapped)) continue;
    const cleaned = candidate.replace(/[。，、；：]+$/, "");
    if (seen.has(cleaned)) continue;
    seen.add(cleaned);
    tokens.push(cleaned);
  }
  return tokens;
}
function findEmbeddedExternalUrls(value, siteOrigin) {
  const found = /* @__PURE__ */ new Set();
  const origin = safeOrigin(siteOrigin);
  const originPattern = /https?:\/\/([a-z0-9.-]+)/gi;
  let match;
  while ((match = originPattern.exec(value)) !== null) {
    try {
      const candidateOrigin = `https://${match[1].toLowerCase()}`;
      if (candidateOrigin !== origin && !match[1].includes(".")) continue;
      if (new URL(candidateOrigin).origin !== origin) found.add(new URL(candidateOrigin).origin);
    } catch {
    }
  }
  return [...found];
}
function safeOrigin(base) {
  try {
    return new URL(base).origin;
  } catch {
    return base.replace(/\/+$/, "");
  }
}
function resolveLink(raw, repId, tag, baseUri, siteOrigin, resourceMirror) {
  const { value: normalized, rounds } = unwrapEncoding(raw);
  const trimmed = normalized;
  const lower = trimmed.toLowerCase();
  if (lower.startsWith("javascript:") || lower.startsWith("vbscript:") || lower.startsWith("data:text/html")) {
    return {
      repId,
      tag,
      raw,
      normalized: trimmed,
      canonical: trimmed,
      kind: "unsafe",
      embeddedExternal: [],
      rounds
    };
  }
  if (lower.startsWith("data:image/")) {
    return {
      repId,
      tag,
      raw,
      normalized: trimmed,
      canonical: trimmed,
      kind: "data-image",
      embeddedExternal: [],
      rounds
    };
  }
  const base = baseUri && /^[a-z][a-z0-9+.-]*:\/\//i.test(baseUri) ? baseUri : siteOrigin;
  let canonical;
  let kind;
  let embeddedExternal = [];
  try {
    const url = new URL(trimmed, base);
    canonical = url.href;
    if (url.protocol === "javascript:" || url.protocol === "vbscript:") {
      kind = "unsafe";
    } else if (url.protocol === "data:") {
      kind = url.pathname.startsWith("image/") ? "data-image" : "unsafe";
    } else if (url.protocol === "http:" || url.protocol === "https:") {
      kind = url.origin === safeOrigin(siteOrigin) ? "internal" : "external";
      embeddedExternal = findEmbeddedExternalUrls(trimmed, siteOrigin);
      if (embeddedExternal.length > 0 && kind === "internal") {
      }
    } else {
      kind = "unsafe";
    }
  } catch {
    canonical = trimmed;
    kind = "unsafe";
  }
  const decision = {
    repId,
    tag,
    raw,
    normalized: trimmed,
    canonical,
    kind,
    embeddedExternal,
    rounds
  };
  if (resourceMirror && resourceMirror[canonical]) {
    decision.mirrorPath = resourceMirror[canonical];
  }
  return decision;
}
function extractLinksFromText(rep, siteOrigin, resourceMirror) {
  const content = rep.content ?? "";
  const matches = findTextUrlTokens(content);
  const seen = /* @__PURE__ */ new Set();
  const links = [];
  for (const rawUrl of matches) {
    if (seen.has(rawUrl)) continue;
    seen.add(rawUrl);
    links.push(resolveLink(rawUrl, rep.id, "text-url", rep.baseUri, siteOrigin, resourceMirror));
  }
  return links;
}

// src/core/render-safe.ts
var ALLOWED_TAGS = /* @__PURE__ */ new Set([
  "p",
  "div",
  "br",
  "span",
  "b",
  "strong",
  "i",
  "em",
  "u",
  "s",
  "ul",
  "ol",
  "li",
  "a",
  "img",
  "h1",
  "h2",
  "h3",
  "h4",
  "blockquote",
  "hr"
]);
var ALLOWED_ATTRS = {
  a: /* @__PURE__ */ new Set(["href", "target", "rel"]),
  img: /* @__PURE__ */ new Set(["src", "alt", "title"])
};
function safeUrlForAttribute(raw, repId, tag, options) {
  return resolveLink(raw, repId, tag, options.baseUri, options.siteOrigin, options.resourceMirror);
}
function renderNode(node, repId, options) {
  if (node.type === "text") return escapeHtml(node.value);
  const element = node;
  const tag = element.tag;
  if (tag === "#root") return element.children.map((child) => renderNode(child, repId, options)).join("");
  if (!ALLOWED_TAGS.has(tag)) {
    return element.children.map((child) => renderNode(child, repId, options)).join("");
  }
  const allowedAttrs = ALLOWED_ATTRS[tag] ?? /* @__PURE__ */ new Set();
  const attrParts = [];
  for (const [name, value] of Object.entries(element.attrs)) {
    if (name.startsWith("on") || name === "style" || name === "class" || name === "id") continue;
    if (!allowedAttrs.has(name)) continue;
    if (name === "href" || name === "src") {
      const decision = safeUrlForAttribute(value, repId, tag === "a" ? "a" : "img", options);
      if (decision.kind === "unsafe") continue;
      let emitted;
      if (tag === "img" && decision.mirrorPath && options.resolveAssetUrl) {
        emitted = options.resolveAssetUrl(decision.mirrorPath);
      } else if (tag === "a" && options.resolveAnchorHref) {
        emitted = options.resolveAnchorHref(decision);
      } else {
        emitted = decision.canonical;
      }
      attrParts.push(`${name}="${escapeHtml(emitted)}"`);
      if (tag === "img" && options.lazyImages) attrParts.push('loading="lazy"', 'decoding="async"');
      if (tag === "a" && decision.kind === "external") {
        attrParts.push('target="_blank"', 'rel="noopener noreferrer"');
      }
      continue;
    }
    attrParts.push(`${name}="${escapeHtml(value)}"`);
  }
  if (tag === "a" && !attrParts.some((part) => part.startsWith("href="))) {
    return element.children.map((child) => renderNode(child, repId, options)).join("");
  }
  const attrs = attrParts.length > 0 ? ` ${attrParts.join(" ")}` : "";
  if (tag === "br" || tag === "hr" || tag === "img") {
    return `<${tag}${attrs}>`;
  }
  const inner = element.children.map((child) => renderNode(child, repId, options)).join("");
  return `<${tag}${attrs}>${inner}</${tag}>`;
}
function renderSafeHtml(rawHtml, repId, options) {
  const parsed = parseHtmlFragment(rawHtml);
  return parsed.nodes.map((node) => renderNode(node, repId, options)).join("");
}
function linkifyLine(line, options, repId) {
  const pattern = new RegExp(URL_TOKEN_SCAN.source, "gi");
  let output = "";
  let cursor = 0;
  let match;
  while ((match = pattern.exec(line)) !== null) {
    const rawToken = match[0];
    let trailing = "";
    const token = rawToken.replace(/[.,;:'")!*]+$/, (tail) => {
      trailing = tail;
      return "";
    });
    const decision = resolveLink(token, repId, "text-url", void 0, options.siteOrigin, options.resourceMirror);
    const valid = decision.kind !== "unsafe" && /^https?:\/\//i.test(decision.canonical);
    output += escapeHtml(line.slice(cursor, match.index));
    if (valid) {
      const href = options.resolveAnchorHref ? options.resolveAnchorHref(decision) : decision.canonical;
      const external = decision.kind === "external" ? ' target="_blank" rel="noopener noreferrer"' : "";
      output += `<a href="${escapeHtml(href)}"${external}>${escapeHtml(token)}</a>`;
      output += escapeHtml(trailing);
    } else {
      output += escapeHtml(rawToken);
    }
    cursor = match.index + rawToken.length;
    if (pattern.lastIndex === match.index) pattern.lastIndex += 1;
  }
  output += escapeHtml(line.slice(cursor));
  return output;
}
function renderPlainAsHtml(text, options, repId) {
  return normalizeLineEndings(text).split("\n").map((line) => `<p>${linkifyLine(line, options, repId) || "<br>"}</p>`).join("");
}

// src/core/adjudicate.ts
var RULE_VERSION = "clip-rep-priority-2026-12-v1";
var REASON_LABELS = {
  "undeclared-source": "\u6765\u6E90\u672A\u58F0\u660E\uFF1A\u8BE5\u7C98\u8D34\u5305\u6765\u81EA\u672A\u767B\u8BB0\u7684\u534F\u4F5C\u7CFB\u7EDF\u6216\u5916\u90E8\u6765\u6E90\uFF0C\u4E0D\u5F97\u91C7\u4FE1",
  "unsafe-link-scheme": "\u8868\u793A\u4E2D\u5B58\u5728 javascript:/vbscript: \u7B49\u4E0D\u53EF\u5B89\u5168\u627F\u8F7D\u7684\u94FE\u63A5\u534F\u8BAE",
  "external-destination": "\u91C7\u4FE1\u8868\u793A\u643A\u5E26\u7AD9\u5916\u53BB\u5411\u94FE\u63A5",
  "internal-field-conflict": "\u540C\u4E00\u4EFD\u91C7\u4FE1\u8868\u793A\u5185\u90E8\u51FA\u73B0\u4E92\u76F8\u77DB\u76FE\u7684\u90E8\u4F4D\u7F16\u53F7\u6216\u65F6\u6BB5",
  "content-too-short": "\u91C7\u4FE1\u8868\u793A\u53EF\u89C1\u5185\u5BB9\u8FC7\u77ED\uFF0C\u65E0\u6CD5\u6784\u6210\u5B8C\u6574\u62A5\u4FEE\u4FE1\u606F",
  "no-usable-representation": "\u7C98\u8D34\u5305\u5185\u6CA1\u6709\u53EF\u89E3\u91CA\u7684\u6587\u672C\u6216\u4F4D\u56FE\u8868\u793A"
};
var DEFAULT_PRIORITY = ["text/html", "text/plain", "image/png", "image/jpeg", "image/gif", "image/webp"];
function priorityRank(mimeType, priority) {
  const exact = priority.indexOf(mimeType);
  if (exact !== -1) return exact;
  if (mimeType === "text/html") return 0;
  if (mimeType === "text/plain") return 1;
  if (mimeType.startsWith("image/")) return priority.length + 1;
  return priority.length + 2;
}
function interpretRepresentation(rep, siteOrigin, priority) {
  const rank = priorityRank(rep.mimeType, priority);
  if (rep.kind === "html") {
    const parsed = parseHtmlFragment(rep.content ?? "");
    const text = htmlToText(parsed.nodes);
    const links = [];
    const images = [];
    walkNodes(parsed.nodes, (node) => {
      if (node.type !== "element") return;
      if (node.tag === "a" && node.attrs.href !== void 0) {
        links.push(resolveLink(node.attrs.href, rep.id, "a", rep.baseUri, siteOrigin, void 0));
      }
      if (node.tag === "img" && node.attrs.src !== void 0) {
        images.push(resolveLink(node.attrs.src, rep.id, "img", rep.baseUri, siteOrigin, void 0));
      }
    });
    const compact = collapseWhitespace(text);
    const usable = compact.length > 0 || images.length > 0;
    return {
      repId: rep.id,
      mimeType: rep.mimeType,
      kind: rep.kind,
      rank,
      usable,
      degradeReason: usable ? void 0 : "\u7A7A\u5BCC\u6587\u672C\u8868\u793A\uFF08\u89E3\u6790\u540E\u65E0\u53EF\u89C1\u6587\u5B57\u6216\u8D44\u6E90\uFF09",
      text,
      textLength: compact.length,
      fields: extractFields(text),
      links,
      images,
      maxNestingDepth: parsed.maxDepth
    };
  }
  if (rep.kind === "text") {
    const text = normalizeLineEndings(rep.content ?? "").trim();
    const compact = collapseWhitespace(text);
    const links = extractLinksFromText(rep, siteOrigin);
    const usable = compact.length > 0;
    return {
      repId: rep.id,
      mimeType: rep.mimeType,
      kind: rep.kind,
      rank,
      usable,
      degradeReason: usable ? void 0 : "\u7A7A\u6587\u672C\u8868\u793A\uFF08\u4EC5\u7A7A\u767D\u5B57\u7B26\uFF09",
      text,
      textLength: compact.length,
      fields: extractFields(text),
      links,
      images: [],
      maxNestingDepth: 0
    };
  }
  const hasPayload = Boolean(rep.localPath || rep.fileName || (rep.content ?? "").length > 0);
  return {
    repId: rep.id,
    mimeType: rep.mimeType,
    kind: rep.kind,
    rank,
    usable: hasPayload,
    degradeReason: hasPayload ? void 0 : "\u4F4D\u56FE\u6587\u4EF6\u6761\u76EE\u7F3A\u5C11\u53EF\u8BFB\u53D6\u7684\u6587\u4EF6\u5185\u5BB9",
    text: "",
    textLength: 0,
    fields: extractFields(""),
    links: [],
    images: [],
    maxNestingDepth: 0
  };
}
function collectCrossContradictions(interpretations, chosen) {
  const fields = [
    { key: "locationCode", label: "\u90E8\u4F4D\u7F16\u53F7", pick: (i) => i.fields.locationCode },
    { key: "appointmentSlot", label: "\u9884\u7EA6\u65F6\u6BB5", pick: (i) => i.fields.appointmentSlot },
    { key: "description", label: "\u6545\u969C\u63CF\u8FF0", pick: (i) => i.fields.description }
  ];
  const result = [];
  for (const field of fields) {
    const items = interpretations.map((interp) => ({ repId: interp.repId, value: field.pick(interp) })).filter((item) => item.value.length > 0);
    const distinct = [...new Set(items.map((item) => item.value))];
    if (distinct.length > 1 && chosen) {
      result.push({
        field: field.key,
        items,
        chosenRepId: chosen.repId,
        resolvedValue: field.pick(chosen) ?? distinct[0]
      });
    }
  }
  return result;
}
function buildLanding(rep, interp, reasons, offending) {
  const hasLinkViolation = offending.some((entry) => entry.type === "unsafe-link-scheme" || entry.type === "external-destination");
  const primaryCarrier = hasLinkViolation ? "announcement-preview" : "note-editor";
  return {
    representationId: rep.id,
    mimeType: rep.mimeType,
    primaryCarrier,
    carriers: [...CARRIER_IDS],
    reasons,
    offending
  };
}
function adjudicatePackage(pkg, batch) {
  const siteOrigin = batch.siteOrigin;
  const priority = batch.platformPriority?.length > 0 ? batch.platformPriority : DEFAULT_PRIORITY;
  const interpretations = pkg.representations.map((rep) => interpretRepresentation(rep, siteOrigin, priority));
  const usable = interpretations.filter((interp) => interp.usable).sort((a, b) => a.rank - b.rank || interpretations.indexOf(a) - interpretations.indexOf(b));
  const chosenInterp = usable[0] ?? null;
  const chosenRep = chosenInterp ? pkg.representations.find((rep) => rep.id === chosenInterp.repId) ?? null : null;
  const sourceDeclared = Boolean(pkg.source?.declared);
  const reasons = [];
  const offending = [];
  if (!chosenInterp || !chosenRep) {
    reasons.push("no-usable-representation");
  }
  if (!sourceDeclared) {
    reasons.push("undeclared-source");
    if (chosenInterp && chosenRep) {
      for (const link of [...chosenInterp.links, ...chosenInterp.images]) {
        if (link.kind === "external") {
          offending.push({ type: "external-destination", value: link.canonical, repId: link.repId, carrier: "announcement-preview" });
        } else if (link.kind === "unsafe") {
          offending.push({ type: "unsafe-link-scheme", value: link.canonical, repId: link.repId, carrier: "announcement-preview" });
        } else if (link.kind === "internal") {
          for (const embedded of link.embeddedExternal) {
            offending.push({ type: "external-destination", value: embedded, repId: link.repId, carrier: "announcement-preview" });
          }
        }
      }
      if (chosenInterp.kind === "bitmap") {
        offending.push({
          type: "undeclared-source",
          value: chosenRep.fileName ?? chosenRep.localPath ?? chosenRep.id,
          repId: chosenRep.id,
          carrier: "note-editor"
        });
      }
    }
  }
  if (sourceDeclared && chosenInterp && chosenRep) {
    for (const link of [...chosenInterp.links, ...chosenInterp.images]) {
      if (link.kind === "unsafe") {
        reasons.push("unsafe-link-scheme");
        offending.push({ type: "unsafe-link-scheme", value: link.canonical, repId: link.repId, carrier: "announcement-preview" });
      }
    }
    if (chosenInterp.kind === "text" || chosenInterp.kind === "html") {
      if (chosenInterp.fields.allLocationCodes.length > 1) {
        reasons.push("internal-field-conflict");
        for (const code of chosenInterp.fields.allLocationCodes) {
          offending.push({ type: "internal-field-conflict", value: code, repId: chosenRep.id, carrier: "note-editor" });
        }
      }
      if (chosenInterp.fields.allSlots.length > 1) {
        reasons.push("internal-field-conflict");
        for (const slot of chosenInterp.fields.allSlots) {
          offending.push({ type: "internal-field-conflict", value: slot, repId: chosenRep.id, carrier: "note-editor" });
        }
      }
      if (chosenInterp.textLength < 8) {
        reasons.push("content-too-short");
        offending.push({
          type: "content-too-short",
          value: chosenInterp.text.slice(0, 32) || "(empty)",
          repId: chosenRep.id,
          carrier: "note-editor"
        });
      }
    }
  }
  const verdict = reasons.length > 0 ? "reject" : "accept";
  const contradictions = collectCrossContradictions(interpretations, chosenInterp);
  const visibleText = chosenInterp?.text ?? "";
  const allLinks = chosenInterp?.links ?? [];
  const allImages = chosenInterp?.images ?? [];
  const landing = verdict === "reject" && chosenRep && chosenInterp ? buildLanding(chosenRep, chosenInterp, [...new Set(reasons)], offending) : null;
  const carrierText = {
    "note-editor": visibleText,
    "description-attribute": visibleText,
    "announcement-preview": visibleText
  };
  const carrierLinks = {
    "note-editor": allLinks,
    "description-attribute": allLinks,
    "announcement-preview": allLinks
  };
  const hashSource = [
    pkg.packageId,
    chosenInterp?.repId ?? "",
    visibleText,
    allLinks.map((link) => `${link.tag}:${link.canonical}`).join("|"),
    allImages.map((image) => `${image.tag}:${image.canonical}`).join("|")
  ].join("\n");
  return {
    packageId: pkg.packageId,
    workOrderId: pkg.workOrderId ?? pkg.packageId,
    receivedAt: pkg.receivedAt,
    verdict,
    selectedRepresentationId: chosenInterp?.repId ?? null,
    selectedMimeType: chosenInterp?.mimeType ?? null,
    selectedKind: chosenInterp?.kind ?? null,
    sourceDeclared,
    sourceSystemId: pkg.source.systemId ?? "",
    sourceLabel: pkg.source.label,
    interpretations,
    visibleText,
    fields: chosenInterp?.fields ?? extractFields(""),
    links: allLinks,
    images: allImages,
    carrierText,
    carrierLinks,
    contradictions,
    landing,
    reasons: [...new Set(reasons)],
    adjudicationMs: 0,
    ruleVersion: RULE_VERSION,
    contentHash: stableHash(hashSource)
  };
}
function runBatch(batch) {
  const startedAt = (/* @__PURE__ */ new Date(0)).toISOString();
  const samples = [];
  const decisions = [];
  for (const pkg of batch.packages) {
    const start = performance.now();
    const decision = adjudicatePackage(pkg, batch);
    const ms = performance.now() - start;
    decision.adjudicationMs = ms;
    samples.push({ packageId: pkg.packageId, ms });
    decisions.push(decision);
  }
  const sorted = samples.map((sample) => sample.ms).sort((a, b) => a - b);
  const p95Index = Math.min(sorted.length - 1, Math.ceil(sorted.length * 0.95) - 1);
  return {
    batchId: batch.batchId,
    ruleVersion: RULE_VERSION,
    decisions,
    samples,
    p95Ms: sorted.length > 0 ? sorted[Math.max(0, p95Index)] : 0,
    maxMs: sorted.length > 0 ? sorted[sorted.length - 1] : 0,
    startedAt
  };
}

// src/core/audit.ts
function buildAuditRecords(batch, run, runId, recordedAt) {
  return run.decisions.map((decision) => ({
    auditId: `AUD-${batch.batchId}-${decision.packageId}-${runId}`,
    runId,
    batchId: batch.batchId,
    shift: batch.shift,
    operator: batch.operator,
    recordedAt,
    packageId: decision.packageId,
    workOrderId: decision.workOrderId,
    verdict: decision.verdict,
    acceptedRepresentationId: decision.selectedRepresentationId,
    acceptedMimeType: decision.selectedMimeType,
    selectedKind: decision.selectedKind,
    sourceDeclared: decision.sourceDeclared,
    sourceSystemId: decision.sourceSystemId,
    sourceLabel: decision.sourceLabel,
    description: decision.fields.description,
    locationCode: decision.fields.locationCode,
    appointmentSlot: decision.fields.appointmentSlot,
    linkDestinations: decision.links.map((link) => link.canonical),
    imageDestinations: decision.images.map((image) => image.canonical),
    contradictionCount: decision.contradictions.length,
    rejectLanding: decision.landing,
    contentHash: decision.contentHash,
    ruleVersion: decision.ruleVersion
  }));
}
function auditRecordsToJsonl(records) {
  return records.map((record) => JSON.stringify(record)).join("\n") + "\n";
}

// src/core/conclusions.ts
function toBlockedEntry(decision) {
  const landing = decision.landing;
  const reasonText = decision.reasons.join("\u3001");
  const offending = landing?.offending.map((entry) => entry.value).filter(Boolean).slice(0, 3).join("\uFF1B") ?? "";
  const carrierText = (landing?.carriers ?? []).map((carrier) => CARRIER_LABELS[carrier] ?? carrier).join("\u3001");
  return {
    packageId: decision.packageId,
    workOrderId: decision.workOrderId,
    representationId: landing?.representationId ?? decision.selectedRepresentationId,
    mimeType: landing?.mimeType ?? decision.selectedMimeType,
    primaryCarrier: landing?.primaryCarrier ?? null,
    carriers: landing?.carriers ?? [],
    reasons: decision.reasons,
    summary: `[${reasonText}] \u95EE\u9898\u8868\u793A ${landing?.representationId ?? "?"}\uFF08${landing?.mimeType ?? "?"}\uFF09 \u9000\u56DE\u843D\u70B9\uFF1A${carrierText || "\u672A\u6307\u5B9A\u627F\u8F7D\u4F4D\u7F6E"}${offending ? `\uFF1B\u8D8A\u754C\u503C\uFF1A${offending}` : ""}`
  };
}
function buildExit(exitId, title, decisions) {
  const accepted = decisions.filter((decision) => decision.verdict === "accept");
  const blocked = decisions.filter((decision) => decision.verdict === "reject");
  const blockedEntries = blocked.map(toBlockedEntry);
  const go = blocked.length === 0;
  return {
    exitId,
    title,
    go,
    total: decisions.length,
    accepted: accepted.length,
    blocked: blocked.length,
    releasedPackageIds: accepted.map((decision) => decision.packageId),
    blockedEntries,
    statement: go ? `\u672C\u73ED ${accepted.length} \u4E2A\u7C98\u8D34\u5305\u9010\u5305\u88C1\u5B9A\u5747\u4E3A\u53EF\u91C7\u4FE1\uFF0C${title}\u653E\u884C ${accepted.length} \u6761\u5DE5\u5355\u5185\u5BB9\u3002` : `\u672C\u73ED ${blocked.length} \u4E2A\u7C98\u8D34\u5305\u88C1\u5B9A\u9700\u9000\u56DE\uFF0C${title}\u4E0D\u4E88\u653E\u884C\uFF1B${accepted.length} \u4E2A\u53EF\u91C7\u4FE1\u5305\u4E0D\u53D7\u5F71\u54CD\uFF0C\u8D8A\u754C\u6761\u76EE\u987B\u9000\u56DE\u66F4\u6B63\u540E\u91CD\u65B0\u7C98\u8D34\u3002`
  };
}
function buildShiftConclusions(decisions) {
  const noteDelivery = buildExit("note-delivery", "\u5907\u6CE8\u4EA4\u4ED8\u73ED\u7EC4\u51FA\u53E3", decisions);
  const announcementSync = buildExit("announcement-sync", "\u5BF9\u5916\u516C\u544A\u540C\u6B65\u51FA\u53E3", decisions);
  const consistent = noteDelivery.blockedEntries.every((entry) => decisions.find((decision) => decision.packageId === entry.packageId)?.verdict === "reject") && announcementSync.blockedEntries.every((entry) => decisions.find((decision) => decision.packageId === entry.packageId)?.verdict === "reject") && noteDelivery.releasedPackageIds.every((id) => decisions.find((decision) => decision.packageId === id)?.verdict === "accept") && announcementSync.releasedPackageIds.every((id) => decisions.find((decision) => decision.packageId === id)?.verdict === "accept");
  return { noteDelivery, announcementSync, consistent };
}

// src/core/criteria.ts
function canonicalSet(links) {
  const map = /* @__PURE__ */ new Map();
  for (const link of links) map.set(link.canonical, link.kind);
  return map;
}
function verifyAgainstCriteria(batch, criteria, decisions) {
  const decisionById = /* @__PURE__ */ new Map();
  if (decisions) for (const decision of decisions) decisionById.set(decision.packageId, decision);
  const mismatchList = [];
  const falseRejects = [];
  const illegalAccepted = [];
  let verdictAgreement = 0;
  let legalTotal = 0;
  for (const expected of criteria.packages) {
    const pkg = batch.packages.find((item) => item.packageId === expected.packageId);
    const decision = decisionById.get(expected.packageId);
    if (!pkg) {
      mismatchList.push({ packageId: expected.packageId, path: "package", expected: "present in batch", actual: "missing" });
      continue;
    }
    if (!decision) {
      mismatchList.push({ packageId: expected.packageId, path: "decision", expected: "computed", actual: "missing" });
      continue;
    }
    if (expected.legal) legalTotal += 1;
    if (decision.verdict === expected.verdict) verdictAgreement += 1;
    else mismatchList.push({ packageId: expected.packageId, path: "verdict", expected: expected.verdict, actual: decision.verdict });
    if (expected.legal && decision.verdict === "reject") falseRejects.push(expected.packageId);
    if (!expected.legal && decision.verdict === "accept") illegalAccepted.push(expected.packageId);
    if (decision.selectedRepresentationId !== expected.selectedRepresentationId) {
      mismatchList.push({
        packageId: expected.packageId,
        path: "selectedRepresentationId",
        expected: expected.selectedRepresentationId,
        actual: decision.selectedRepresentationId
      });
    }
    if (expected.selectedMimeType !== void 0 && decision.selectedMimeType !== expected.selectedMimeType) {
      mismatchList.push({
        packageId: expected.packageId,
        path: "selectedMimeType",
        expected: expected.selectedMimeType,
        actual: decision.selectedMimeType
      });
    }
    if (decision.sourceDeclared !== expected.sourceDeclared) {
      mismatchList.push({
        packageId: expected.packageId,
        path: "sourceDeclared",
        expected: expected.sourceDeclared,
        actual: decision.sourceDeclared
      });
    }
    if (expected.fields) {
      const checks = [
        ["description", expected.fields.description, decision.fields.description],
        ["locationCode", expected.fields.locationCode, decision.fields.locationCode],
        ["appointmentSlot", expected.fields.appointmentSlot, decision.fields.appointmentSlot]
      ];
      for (const [field, expectedValue, actualValue] of checks) {
        if (expectedValue !== void 0 && expectedValue !== "" && actualValue !== expectedValue) {
          mismatchList.push({ packageId: expected.packageId, path: `fields.${field}`, expected: expectedValue, actual: actualValue });
        }
      }
    }
    if (expected.expectedLinks) {
      const actual = canonicalSet(decision.links);
      for (const expectedLink of expected.expectedLinks) {
        if (!actual.has(expectedLink.canonical)) {
          mismatchList.push({ packageId: expected.packageId, path: "links.canonical", expected: expectedLink.canonical, actual: [...actual.keys()] });
        } else if (expectedLink.kind && actual.get(expectedLink.canonical) !== expectedLink.kind) {
          mismatchList.push({
            packageId: expected.packageId,
            path: "links.kind",
            expected: expectedLink.kind,
            actual: actual.get(expectedLink.canonical)
          });
        }
      }
      if (expected.expectedLinks.length !== decision.links.length) {
        mismatchList.push({
          packageId: expected.packageId,
          path: "links.count",
          expected: expected.expectedLinks.length,
          actual: decision.links.length
        });
      }
    }
    if (expected.expectedImages) {
      const actual = canonicalSet(decision.images);
      for (const expectedImage of expected.expectedImages) {
        if (!actual.has(expectedImage.canonical)) {
          mismatchList.push({ packageId: expected.packageId, path: "images.canonical", expected: expectedImage.canonical, actual: [...actual.keys()] });
        }
      }
    }
    if (expected.expectedContradictionFields) {
      const actualFields = decision.contradictions.map((item) => item.field).sort();
      const expectedFields = [...expected.expectedContradictionFields].sort();
      if (JSON.stringify(actualFields) !== JSON.stringify(expectedFields)) {
        mismatchList.push({ packageId: expected.packageId, path: "contradictions", expected: expectedFields, actual: actualFields });
      }
    }
    if (expected.landing) {
      const landing = decision.landing;
      if (!landing) {
        mismatchList.push({ packageId: expected.packageId, path: "landing", expected: expected.landing, actual: null });
      } else {
        if (landing.representationId !== expected.landing.representationId) {
          mismatchList.push({ packageId: expected.packageId, path: "landing.representationId", expected: expected.landing.representationId, actual: landing.representationId });
        }
        if (landing.primaryCarrier !== expected.landing.primaryCarrier) {
          mismatchList.push({ packageId: expected.packageId, path: "landing.primaryCarrier", expected: expected.landing.primaryCarrier, actual: landing.primaryCarrier });
        }
        const carriersMatch = JSON.stringify([...landing.carriers].sort()) === JSON.stringify([...expected.landing.carriers].sort());
        if (!carriersMatch) {
          mismatchList.push({ packageId: expected.packageId, path: "landing.carriers", expected: expected.landing.carriers, actual: landing.carriers });
        }
        const reasonsMatch = JSON.stringify([...landing.reasons].sort()) === JSON.stringify([...expected.landing.reasons].sort());
        if (!reasonsMatch) {
          mismatchList.push({ packageId: expected.packageId, path: "landing.reasons", expected: expected.landing.reasons, actual: landing.reasons });
        }
        if (expected.landing.offendingTypes) {
          const actualTypes = [...new Set(landing.offending.map((entry) => entry.type))].sort();
          const expectedTypes = [...expected.landing.offendingTypes].sort();
          if (JSON.stringify(actualTypes) !== JSON.stringify(expectedTypes)) {
            mismatchList.push({ packageId: expected.packageId, path: "landing.offendingTypes", expected: expectedTypes, actual: actualTypes });
          }
        }
      }
    } else if (decision.landing) {
      mismatchList.push({ packageId: expected.packageId, path: "landing", expected: null, actual: decision.landing });
    }
  }
  return {
    total: criteria.packages.length,
    legalTotal,
    mismatches: mismatchList,
    mismatchCount: mismatchList.length,
    falseRejects,
    falseRejectRate: legalTotal > 0 ? falseRejects.length / legalTotal : 0,
    illegalAccepted,
    verdictAgreement
  };
}

// src/web/main.ts
var markers = { bootAt: performance.now(), noteInteractive: 0, announcementRendered: 0 };
window.__DISPATCH_MARKERS__ = markers;
function qs(selector) {
  const element = document.querySelector(selector);
  if (!element) throw new Error(`missing element: ${selector}`);
  return element;
}
function percentile(values, p) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.ceil(sorted.length * p) - 1);
  return sorted[Math.max(0, index)];
}
function toast(message, isError = false) {
  let host = document.querySelector(".toast");
  if (!host) {
    host = document.createElement("div");
    host.className = "toast";
    document.body.appendChild(host);
  }
  host.textContent = message;
  host.classList.toggle("error", isError);
  requestAnimationFrame(() => host?.classList.add("show"));
  window.setTimeout(() => host?.classList.remove("show"), 3600);
}
var state = null;
function assetBaseUrl(batch, batchUrl) {
  return new URL(batch.assetRoot ?? "./", batchUrl);
}
function bitmapFigure(rep, assetBase) {
  const src = rep.localPath ? new URL(rep.localPath, assetBase).href : rep.content ?? "";
  const size = rep.width && rep.height ? ` ${rep.width}\xD7${rep.height}` : "";
  return `<figure class="bitmap-figure"><img src="${escapeHtml(src)}" alt="${escapeHtml(rep.fileName ?? rep.id)}" loading="lazy"><figcaption>\u4F4D\u56FE\u6587\u4EF6\u6761\u76EE\uFF1A${escapeHtml(rep.fileName ?? rep.id)}${size}${rep.sizeBytes ? ` \xB7 ${rep.sizeBytes} B` : ""}</figcaption></figure>`;
}
function carrierBodyHtml(pkg, decision, lazyImages = false) {
  const rep = pkg.representations.find((item) => item.id === decision.selectedRepresentationId);
  if (!rep) return "";
  const base = state ? assetBaseUrl(state.batch, state.batchUrl) : new URL(".", window.location.href);
  const options = {
    siteOrigin: state?.batch.siteOrigin ?? "https://repair.example.gov.cn",
    baseUri: rep.baseUri,
    resourceMirror: pkg.resourceMirror,
    resolveAssetUrl: (mirrorPath) => new URL(mirrorPath, base).href,
    resolveAnchorHref: (link) => link.canonical,
    lazyImages
  };
  let body;
  if (rep.kind === "html") {
    body = renderSafeHtml(rep.content ?? "", rep.id, options);
  } else if (rep.kind === "text") {
    body = renderPlainAsHtml(rep.content ?? "", options, rep.id);
  } else {
    body = bitmapFigure(rep, base);
  }
  if (rep.kind !== "bitmap") {
    for (const bitmap of pkg.representations.filter((item) => item.kind === "bitmap")) {
      body += bitmapFigure(bitmap, base);
    }
  }
  return body;
}
function sourceBadge(declared, label) {
  const cls = declared ? "badge-declared" : "badge-undeclared";
  const text = declared ? "\u5DF2\u58F0\u660E\u534F\u4F5C\u7CFB\u7EDF" : "\u672A\u58F0\u660E\u6765\u6E90";
  return `<span class="badge ${cls}" title="${escapeHtml(label)}">${text}</span>`;
}
function verdictBadge(verdict) {
  return verdict === "accept" ? '<span class="badge badge-accept">\u53EF\u91C7\u4FE1</span>' : '<span class="badge badge-reject">\u9700\u9000\u56DE</span>';
}
function renderHeader() {
  if (!state) return;
  qs("#shift-text").textContent = state.batch.shift;
  qs("#operator-text").textContent = `\u503C\u73ED\u5458 ${state.batch.operator.replace("\u503C\u73ED\u5458\xB7", "")}`;
  qs("#batch-text").textContent = `\u6279\u6B21 ${state.batch.batchId}`;
  qs("#rule-version").textContent = state.run.ruleVersion;
}
function renderMetrics() {
  if (!state) return;
  const decisions = state.run.decisions;
  qs("#m-total").textContent = String(decisions.length);
  qs("#m-accept").textContent = String(decisions.filter((d) => d.verdict === "accept").length);
  qs("#m-reject").textContent = String(decisions.filter((d) => d.verdict === "reject").length);
  const leaked = decisions.filter((d) => d.verdict === "accept" && !d.sourceDeclared).length;
  qs("#m-leak").textContent = String(leaked);
  const samples = state.run.samples.map((s) => s.ms);
  qs("#m-p95").textContent = `${percentile(samples, 0.95).toFixed(2)} ms`;
  qs("#m-max").textContent = `${Math.max(...samples).toFixed(2)} ms`;
}
function renderExitBars() {
  if (!state) return;
  const { noteDelivery, announcementSync } = state.conclusions;
  const renderCard = (exit, badgeId, statementId, countsId, blocksId, cardId) => {
    const card = qs(`#${cardId}`);
    card.dataset.state = exit.go ? "go" : "no-go";
    const badge = qs(`#${badgeId}`);
    badge.dataset.state = exit.go ? "go" : "no-go";
    badge.textContent = exit.go ? "\u53EF\u653E\u884C" : "\u4E0D\u4E88\u653E\u884C";
    qs(`#${statementId}`).textContent = exit.statement;
    qs(`#${countsId}`).textContent = `\u5171 ${exit.total} \u5305 \xB7 \u53EF\u91C7\u4FE1 ${exit.accepted} \xB7 \u9700\u9000\u56DE ${exit.blocked}`;
    const blocks = qs(`#${blocksId}`);
    blocks.innerHTML = exit.blockedEntries.map((entry) => `<li><strong>${escapeHtml(entry.packageId)}</strong>\uFF08\u5DE5\u5355 ${escapeHtml(entry.workOrderId)}\uFF09<br>${escapeHtml(entry.summary)}</li>`).join("");
  };
  renderCard(noteDelivery, "exit-note-badge", "exit-note-statement", "exit-note-counts", "exit-note-blocks", "exit-note-card");
  renderCard(announcementSync, "exit-announce-badge", "exit-announce-statement", "exit-announce-counts", "exit-announce-blocks", "exit-announce-card");
}
function renderPackageList() {
  if (!state) return;
  const list = qs("#package-list");
  list.innerHTML = state.batch.packages.map((pkg) => {
    const decision = state.run.decisions.find((d) => d.packageId === pkg.packageId);
    if (!decision) return "";
    const selectedRep = pkg.representations.find((r) => r.id === decision.selectedRepresentationId);
    const current = pkg.packageId === state.selectedId;
    return `<li>
      <button type="button" class="pkg-row" data-package-id="${escapeHtml(pkg.packageId)}" aria-current="${current}">
        <span class="pkg-row-top">
          <span class="pkg-row-id">${escapeHtml(pkg.packageId)}</span>
          ${verdictBadge(decision.verdict)}
          <span class="pkg-row-badges">${sourceBadge(decision.sourceDeclared, decision.sourceLabel)}</span>
        </span>
        <span class="pkg-row-wo">${escapeHtml(pkg.workOrderId ?? pkg.packageId)} \xB7 ${escapeHtml(selectedRep?.mimeType ?? "\u2014")}</span>
        <span class="pkg-row-title">${escapeHtml(pkg.title ?? "")}</span>
      </button>
    </li>`;
  }).join("");
  qs("#package-list-hint").textContent = `${state.batch.packages.length} \u5305 \xB7 \u70B9\u51FB\u5207\u6362\u627F\u8F7D\u8BED\u5883`;
}
function renderPkgHead(pkg, decision) {
  const head = qs("#pkg-head");
  const selectedRep = pkg.representations.find((r) => r.id === decision.selectedRepresentationId);
  const reasonsHtml = decision.reasons.map((code) => `<span class="reason-chip">${escapeHtml(code)}</span>${escapeHtml(REASON_LABELS[code] ?? code)}`).join("<br>");
  const contradictionsHtml = decision.contradictions.length > 0 ? `<div class="contradiction-note"><strong>\u8868\u793A\u95F4\u77DB\u76FE\u5DF2\u6309\u5E73\u53F0\u4F18\u5148\u7EA7\u88C1\u5B9A\uFF1A</strong>${decision.contradictions.map((c) => `\u5B57\u6BB5 ${c.field}\uFF1A` + c.items.map((item) => `${item.repId}=${item.value}`).join("\uFF1B") + ` \u2192 \u91C7\u4FE1 ${c.chosenRepId} \u7684\u300C${c.resolvedValue}\u300D`).join("<br>")}</div>` : "";
  head.innerHTML = `
    <div class="pkg-head-top">
      <div>
        <h2>${escapeHtml(pkg.packageId)} \xB7 ${escapeHtml(pkg.title ?? "")}</h2>
        <div class="pkg-head-meta">
          <span>\u5DE5\u5355 ${escapeHtml(pkg.workOrderId ?? pkg.packageId)}</span>
          <span>\u63A5\u6536 ${escapeHtml(pkg.receivedAt)}</span>
          <span>\u6765\u6E90\uFF1A${escapeHtml(decision.sourceLabel)}</span>
        </div>
      </div>
      <div class="verdict-banner ${decision.verdict}">${decision.verdict === "accept" ? "\u2713 \u53EF\u91C7\u4FE1" : "\u2715 \u9700\u9000\u56DE"}</div>
    </div>
    <div class="decision-why">
      <div class="kv">\u5E73\u53F0\u4F18\u5148\u7EA7\u91C7\u4FE1\u8868\u793A\uFF1A<code>${escapeHtml(decision.selectedRepresentationId ?? "\u65E0")}</code>
        <span class="badge badge-mime">${escapeHtml(decision.selectedMimeType ?? "\u2014")}</span>
        ${selectedRep ? `<span>\u8868\u793A\u6807\u8BC6 ${escapeHtml(selectedRep.id)}\uFF0C\u4F18\u5148\u7EA7\u5E8F\u4F4D ${decision.interpretations.find((i) => i.repId === selectedRep.id)?.rank ?? "\u2014"}</span>` : ""}
      </div>
      ${decision.verdict === "reject" ? `<div>${reasonsHtml}</div>` : "<div>\u9009\u5B9A\u8868\u793A\u901A\u8FC7\u6765\u6E90\u95F8\u95E8\u3001\u5185\u5BB9\u5B8C\u6574\u6027\u4E0E\u94FE\u63A5\u534F\u8BAE\u68C0\u67E5\uFF0C\u4E09\u5904\u627F\u8F7D\u8BED\u5883\u4F7F\u7528\u540C\u4E00\u89E3\u91CA\u7ED3\u679C\u3002</div>"}
      ${contradictionsHtml}
    </div>`;
}
function renderRepStrip(pkg, decision) {
  const strip = qs("#rep-strip");
  strip.innerHTML = pkg.representations.map((rep) => {
    const interp = decision.interpretations.find((item) => item.repId === rep.id);
    const selected = rep.id === decision.selectedRepresentationId;
    let reason = "";
    if (selected) reason = '<div class="rep-reason">\u2714 \u6309\u5E73\u53F0\u4F18\u5148\u7EA7\u88AB\u9009\u5B9A\u4E3A\u91C7\u4FE1\u8868\u793A</div>';
    else if (interp && !interp.usable) reason = `<div class="rep-reason dim">\u672A\u9009\u7528\uFF1A${escapeHtml(interp.degradeReason ?? "\u4E0D\u53EF\u7528\u8868\u793A")}</div>`;
    else if (interp) reason = `<div class="rep-reason dim">\u672A\u9009\u7528\uFF1A\u5E73\u53F0\u4F18\u5148\u7EA7\u5E8F\u4F4D ${interp.rank} \u4F4E\u4E8E ${decision.selectedRepresentationId}\uFF08\u5E8F\u4F4D ${decision.interpretations.find((i) => i.repId === decision.selectedRepresentationId)?.rank ?? "?"}\uFF09</div>`;
    const detail = rep.kind === "bitmap" ? `\u4F4D\u56FE\u6587\u4EF6\u6761\u76EE ${rep.width ?? "?"}\xD7${rep.height ?? "?"} \xB7 ${rep.fileName ?? rep.localPath ?? ""}` : `\u53EF\u89C1\u6587\u5B57 ${interp?.textLength ?? 0} \u5B57 \xB7 \u94FE\u63A5 ${interp?.links.length ?? 0} \xB7 \u56FE\u7247\u5F15\u7528 ${interp?.images.length ?? 0} \xB7 \u6700\u6DF1\u5D4C\u5957 ${interp?.maxNestingDepth ?? 0}`;
    return `<article class="rep-card ${selected ? "selected" : ""} ${decision.verdict === "reject" && selected ? "rejected-rep" : ""}">
      ${selected ? '<span class="rep-ribbon">\u5E73\u53F0\u91C7\u4FE1</span>' : ""}
      <div class="rep-card-head">
        <span class="rep-id">${escapeHtml(rep.id)}</span>
        <span class="badge badge-mime">${escapeHtml(rep.mimeType)}</span>
        ${rep.source ? sourceBadge(rep.source.declared, rep.source.label) : ""}
      </div>
      <div class="rep-meta"><span>${escapeHtml(detail)}</span>${rep.note ? `<span>\u5907\u6CE8\uFF1A${escapeHtml(rep.note)}</span>` : ""}</div>
      ${reason}
    </article>`;
  }).join("");
}
function renderNoteCarrier(pkg, decision) {
  const editor = qs("#note-editor");
  const quarantine = qs("#note-quarantine");
  const status = qs("#note-status");
  editor.dataset.packageId = pkg.packageId;
  if (decision.verdict === "accept") {
    editor.removeAttribute("data-quarantined");
    editor.innerHTML = carrierBodyHtml(pkg, decision);
    quarantine.hidden = true;
    quarantine.innerHTML = "";
    status.textContent = "\u5DF2\u5199\u5165\u91C7\u4FE1\u5185\u5BB9 \xB7 \u53EF\u7F16\u8F91";
    status.style.color = "var(--ok)";
  } else {
    editor.setAttribute("data-quarantined", "true");
    editor.innerHTML = '<p class="editor-placeholder">\u8BE5\u7C98\u8D34\u5305\u5DF2\u88C1\u5B9A\u300C\u9700\u9000\u56DE\u300D\uFF0C\u95EE\u9898\u8868\u793A\u672A\u5199\u5165\u5907\u6CE8\u7F16\u8F91\u533A\u3002\u8BF7\u6309\u4E0B\u65B9\u9000\u56DE\u843D\u70B9\u66F4\u6B63\u540E\u91CD\u65B0\u7C98\u8D34\u3002</p>';
    quarantine.hidden = false;
    const landing = decision.landing;
    quarantine.innerHTML = `
      <h4>\u9000\u56DE\u5B9A\u4F4D\uFF08\u9000\u56DE\u843D\u70B9\uFF09</h4>
      <p>\u95EE\u9898\u8868\u793A\uFF1A<code>${escapeHtml(landing?.representationId ?? decision.selectedRepresentationId ?? "?")}</code>\uFF08${escapeHtml(landing?.mimeType ?? decision.selectedMimeType ?? "?")}\uFF09</p>
      <p>\u4E3B\u8981\u627F\u8F7D\u4F4D\u7F6E\uFF1A<code>${escapeHtml(landing?.primaryCarrier ?? "?")}</code>\uFF08${CARRIER_LABELS[landing?.primaryCarrier ?? "note-editor"]}\uFF09\uFF1B\u4E09\u5904\u8BED\u5883\u5747\u4E0D\u653E\u884C\uFF1A${(landing?.carriers ?? []).map((c) => CARRIER_LABELS[c]).join("\u3001")}</p>
      <p>\u95EE\u9898\u539F\u56E0\uFF1A${decision.reasons.map((code) => `${escapeHtml(REASON_LABELS[code] ?? code)}`).join("\uFF1B")}</p>
      ${landing?.offending.length ? `<p>\u8D8A\u754C\u503C\uFF1A${landing.offending.map((o) => `<code>${escapeHtml(o.value)}</code>`).join(" ")}` : ""}`;
    status.textContent = "\u5DF2\u9694\u79BB \xB7 \u672A\u5199\u5165";
    status.style.color = "var(--bad)";
  }
}
function renderDescriptionCarrier(pkg, decision) {
  const textarea = qs("#description-property");
  const host = qs("#description-attr-host");
  const ariaCell = qs("#attr-aria");
  const dataTextCell = qs("#attr-data-text");
  const linksJsonCell = qs("#attr-links-json");
  const titleCell = qs("#attr-title");
  const list = qs("#description-link-list");
  void pkg;
  if (decision.verdict === "accept") {
    const text = decision.visibleText;
    textarea.value = text;
    host.title = text;
    host.setAttribute("data-remark-text", text);
    const aria = `\u5DE5\u5355\u8BF4\u660E\uFF1A${decision.fields.description || "\uFF08\u65E0\u6587\u5B57\u63CF\u8FF0\uFF09"}\uFF1B\u90E8\u4F4D\u7F16\u53F7\uFF1A${decision.fields.locationCode || "\uFF08\u65E0\uFF09"}\uFF1B\u9884\u7EA6\u65F6\u6BB5\uFF1A${decision.fields.appointmentSlot || "\uFF08\u65E0\uFF09"}`;
    host.setAttribute("aria-description", aria);
    ariaCell.textContent = aria;
    titleCell.textContent = text.length > 120 ? `${text.slice(0, 120)}\u2026` : text;
    dataTextCell.textContent = text.length > 160 ? `${text.slice(0, 160)}\u2026\uFF08\u5B8C\u6574\u503C\u89C1 textarea \u4E0E data-remark-text\uFF09` : text;
    const allTargets = [...decision.links, ...decision.images];
    const json = JSON.stringify(allTargets.map((link) => ({ tag: link.tag, canonical: link.canonical, kind: link.kind, rounds: link.rounds })));
    host.setAttribute("data-resolved-links", json);
    linksJsonCell.textContent = json.length > 400 ? `${json.slice(0, 400)}\u2026` : json;
    list.innerHTML = allTargets.length === 0 ? '<li class="link-meta">\u672C\u5305\u91C7\u4FE1\u8868\u793A\u4E0D\u542B\u94FE\u63A5\u6216\u8D44\u6E90\u5F15\u7528\u3002</li>' : allTargets.map((link) => `<li>
          <span><span class="link-kind ${link.kind}">${link.kind}</span><span class="badge badge-mime">${link.tag}</span>
          <a href="${escapeHtml(link.canonical)}" target="_blank" rel="noopener noreferrer">${escapeHtml(link.canonical)}</a></span>
          <span class="link-meta">\u6765\u81EA\u8868\u793A ${escapeHtml(link.repId)} \xB7 \u7F16\u7801\u5F52\u4E00\u5316 ${link.rounds} \u8F6E${link.mirrorPath ? ` \xB7 \u672C\u5730\u8D44\u6E90\u955C\u50CF ${escapeHtml(link.mirrorPath)}` : ""}</span>
        </li>`).join("");
  } else {
    const statusText = `\uFF08\u9700\u9000\u56DE\uFF1A${decision.reasons.map((code) => REASON_LABELS[code] ?? code).join("\uFF1B")}\u3002\u95EE\u9898\u8868\u793A\u672A\u5199\u5165\u8BF4\u660E\u5C5E\u6027\u3002\uFF09`;
    textarea.value = statusText;
    host.title = statusText;
    host.setAttribute("data-remark-text", statusText);
    host.setAttribute("aria-description", "\u8BE5\u7C98\u8D34\u5305\u9700\u9000\u56DE\uFF0C\u8BF4\u660E\u5C5E\u6027\u672A\u627F\u8F7D\u539F\u59CB\u5185\u5BB9");
    host.setAttribute("data-resolved-links", "[]");
    ariaCell.textContent = "\u8BE5\u7C98\u8D34\u5305\u9700\u9000\u56DE\uFF0C\u8BF4\u660E\u5C5E\u6027\u672A\u627F\u8F7D\u539F\u59CB\u5185\u5BB9";
    titleCell.textContent = statusText;
    dataTextCell.textContent = statusText;
    linksJsonCell.textContent = "[]";
    list.innerHTML = '<li class="link-meta">\u8BE5\u5305\u672A\u83B7\u91C7\u4FE1\uFF0C\u94FE\u63A5\u53BB\u5411\u4E0D\u5199\u5165\u8BF4\u660E\u5C5E\u6027\uFF1B\u5B8C\u6574\u89E3\u91CA\u89C1\u6838\u5FC3\u88C1\u5B9A\u62A5\u544A\u4E0E\u53D6\u8BC1\u68C0\u89C6\u3002</li>';
  }
}
function announcementCardHtml(pkg, decision, blocked, lazyImages = false) {
  const sourceLine = `\u6765\u6E90\u5F52\u5C5E\uFF1A${escapeHtml(decision.sourceLabel)}${decision.sourceDeclared ? "\uFF08\u5DF2\u58F0\u660E\u534F\u4F5C\u7CFB\u7EDF\uFF09" : "\uFF08\u672A\u58F0\u660E\u6765\u6E90\uFF09"}`;
  if (blocked) {
    return `<article class="ann-card blocked" data-package-id="${escapeHtml(pkg.packageId)}" data-verdict="reject">
      <header class="ann-head"><span class="ann-badge">\u516C\u544A\u62E6\u622A</span><h4>\u8BE5\u6761\u76EE\u672A\u901A\u8FC7\u91C7\u4FE1</h4><span class="ann-wo">${escapeHtml(decision.workOrderId)}</span></header>
      <div class="ann-blocked-body">\u88C1\u5B9A\uFF1A\u9700\u9000\u56DE\uFF08${decision.reasons.map((c) => escapeHtml(REASON_LABELS[c] ?? c)).join("\uFF1B")}\uFF09\u3002<br>\u9000\u56DE\u843D\u70B9\uFF1A${escapeHtml(decision.landing?.representationId ?? "?")} @ ${escapeHtml(decision.landing?.primaryCarrier ?? "?")}\uFF1B\u5BF9\u5916\u516C\u544A\u9884\u89C8\u4E0D\u5448\u73B0\u5176\u6587\u5B57\u4E0E\u94FE\u63A5\u3002</div>
      <footer class="ann-footer">${sourceLine}</footer></article>`;
  }
  const meta = [
    decision.fields.locationCode ? `<span>\u90E8\u4F4D\u7F16\u53F7\uFF1A${escapeHtml(decision.fields.locationCode)}</span>` : "",
    decision.fields.appointmentSlot ? `<span>\u9884\u7EA6\u65F6\u6BB5\uFF1A${escapeHtml(decision.fields.appointmentSlot)}</span>` : ""
  ].join("");
  return `<article class="ann-card" data-package-id="${escapeHtml(pkg.packageId)}" data-verdict="accept">
    <header class="ann-head"><span class="ann-badge">\u793E\u533A\u8BBE\u65BD\u62A5\u4FEE\u516C\u544A</span><h4>\u62A5\u4FEE\u4FE1\u606F\u516C\u793A</h4><span class="ann-wo">${escapeHtml(decision.workOrderId)}</span></header>
    <div class="ann-meta">${meta}</div>
    <div class="ann-body">${carrierBodyHtml(pkg, decision, lazyImages)}</div>
    <footer class="ann-footer">\u53D1\u5E03\u5355\u4F4D\uFF1A\u793E\u533A\u7269\u4E1A\u6D3E\u5355\u53F0 \xB7 ${sourceLine} \xB7 \u5185\u5BB9\u4E0E\u5907\u6CE8\u7F16\u8F91\u533A\u540C\u6E90\u540C\u53BB\u5411</footer>
  </article>`;
}
function renderAnnouncementSelected() {
  if (!state) return;
  const preview = qs("#announcement-preview");
  const pkg = state.batch.packages.find((p) => p.packageId === state.selectedId);
  const decision = state.run.decisions.find((d) => d.packageId === state.selectedId);
  if (!pkg || !decision) return;
  preview.dataset.pending = "false";
  preview.innerHTML = announcementCardHtml(pkg, decision, decision.verdict === "reject");
  markers.announcementRendered = performance.now();
  const status = qs("#announce-status");
  status.textContent = decision.verdict === "accept" ? "\u5DF2\u5EF6\u8FDF\u5448\u73B0 \xB7 \u4E0E\u5907\u6CE8\u540C\u6E90" : "\u5DF2\u62E6\u622A \xB7 \u4E0D\u5448\u73B0\u8D8A\u754C\u5185\u5BB9";
}
function scheduleAnnouncement() {
  if (!state) return;
  const preview = qs("#announcement-preview");
  preview.dataset.pending = "true";
  preview.innerHTML = '<div class="skeleton">\u516C\u544A\u9884\u89C8\u4E3A\u975E\u9996\u5C4F\u5185\u5BB9\uFF0C\u5907\u6CE8\u533A\u53EF\u4EA4\u4E92\u540E\u518D\u5EF6\u8FDF\u5448\u73B0\u2026</div>';
  qs("#announce-status").textContent = "\u975E\u9996\u5C4F \xB7 \u5EF6\u8FDF\u5448\u73B0";
  if (state.announceTimer !== null) window.clearTimeout(state.announceTimer);
  const deferred = new URLSearchParams(location.search).get("announce") === "defer";
  const delay = deferred ? 900 : 0;
  const schedule = () => {
    state.announceTimer = window.setTimeout(() => {
      state.announceTimer = null;
      renderAnnouncementSelected();
    }, delay);
  };
  if (delay > 0) {
    schedule();
  } else if (typeof requestIdleCallback === "function") {
    requestIdleCallback(schedule, { timeout: 250 });
  } else {
    window.setTimeout(schedule, 40);
  }
}
function renderBoard() {
  if (!state || state.boardDone) return;
  const board = qs("#announcement-board");
  const accepted = state.batch.packages.filter((pkg) => {
    const decision = state.run.decisions.find((d) => d.packageId === pkg.packageId);
    return decision?.verdict === "accept";
  });
  board.innerHTML = accepted.map((pkg) => {
    const decision = state.run.decisions.find((d) => d.packageId === pkg.packageId);
    return announcementCardHtml(pkg, decision, false, true);
  }).join("");
  state.boardDone = true;
}
function renderRawInspector(pkg) {
  const host = qs("#raw-inspector");
  host.innerHTML = pkg.representations.map((rep) => {
    if (rep.kind === "bitmap") {
      const base = state ? assetBaseUrl(state.batch, state.batchUrl) : new URL(".", window.location.href);
      const src = rep.localPath ? new URL(rep.localPath, base).href : "";
      return `<details class="raw-details" open><summary>${escapeHtml(rep.id)} \xB7 ${escapeHtml(rep.mimeType)} \xB7 \u4F4D\u56FE\u6761\u76EE</summary>
        <div class="raw-bitmap"><img src="${escapeHtml(src)}" alt="${escapeHtml(rep.fileName ?? rep.id)}"></div></details>`;
    }
    const body = rep.content ?? "";
    return `<details class="raw-details" ${rep.id === state?.selectedId ? "" : ""}>
      <summary>${escapeHtml(rep.id)} \xB7 ${escapeHtml(rep.mimeType)} \xB7 ${body.length} \u5B57\u7B26</summary>
      <pre class="raw-pre"></pre></details>`;
  }).join("");
  const details = host.querySelectorAll(".raw-details");
  pkg.representations.forEach((rep, index) => {
    if (rep.kind !== "bitmap") {
      const pre = details[index]?.querySelector(".raw-pre");
      if (pre) pre.textContent = rep.content ?? "";
    }
  });
}
function renderAuditTable() {
  if (!state) return;
  const tbody = qs("#audit-tbody");
  tbody.innerHTML = state.audit.map((record) => `<tr>
    <td><code>${escapeHtml(record.packageId)}</code><br><span class="pkg-row-wo">${escapeHtml(record.workOrderId)}</span></td>
    <td>${verdictBadge(record.verdict)}</td>
    <td><code>${escapeHtml(record.acceptedRepresentationId ?? "\u2014")}</code><br><span class="badge badge-mime">${escapeHtml(record.acceptedMimeType ?? "\u2014")}</span></td>
    <td>${sourceBadge(record.sourceDeclared, record.sourceLabel)}<br><span class="link-meta">${escapeHtml(record.sourceSystemId || "\u65E0\u7CFB\u7EDF\u6807\u8BC6")}</span></td>
    <td>${escapeHtml(record.locationCode || "\u2014")}<br><span class="link-meta">${escapeHtml(record.appointmentSlot || "")}</span></td>
    <td>${record.linkDestinations.length + record.imageDestinations.length} \u6761<br><span class="link-meta">${escapeHtml(record.linkDestinations[0] ?? record.imageDestinations[0] ?? "\u65E0")}</span></td>
    <td><code>${escapeHtml(record.contentHash)}</code></td>
  </tr>`).join("");
}
function renderWorkbench() {
  if (!state) return;
  const pkg = state.batch.packages.find((p) => p.packageId === state.selectedId) ?? state.batch.packages[0];
  if (!pkg) return;
  state.selectedId = pkg.packageId;
  const decision = state.run.decisions.find((d) => d.packageId === pkg.packageId);
  if (!decision) return;
  renderPackageList();
  renderPkgHead(pkg, decision);
  renderRepStrip(pkg, decision);
  renderNoteCarrier(pkg, decision);
  renderDescriptionCarrier(pkg, decision);
  renderRawInspector(pkg);
  scheduleAnnouncement();
}
function performExit(exitId) {
  if (!state) throw new Error("app not ready");
  const conclusion = exitId === "note-delivery" ? state.conclusions.noteDelivery : state.conclusions.announcementSync;
  const manifest = {
    exitId,
    title: conclusion.title,
    createdAt: (/* @__PURE__ */ new Date()).toISOString(),
    go: conclusion.go,
    releasedPackageIds: conclusion.releasedPackageIds,
    blockedEntries: conclusion.blockedEntries,
    statement: conclusion.statement
  };
  state.exitManifests[exitId] = manifest;
  const host = qs(exitId === "note-delivery" ? "#manifest-note" : "#manifest-announcement");
  host.hidden = false;
  host.classList.toggle("blocked-attempt", !manifest.go);
  host.innerHTML = manifest.go ? `\u2714 \u5DF2\u751F\u6210${escapeHtml(manifest.title)}\u6E05\u5355\uFF1A\u653E\u884C <code>${manifest.releasedPackageIds.length}</code> \u5355\uFF08${manifest.releasedPackageIds.slice(0, 8).map((id) => `<code>${escapeHtml(id)}</code>`).join(" ")}${manifest.releasedPackageIds.length > 8 ? " \u2026" : ""}\uFF09\u3002\u6E05\u5355\u4E0E\u7559\u75D5\u540C\u6B65\u5199\u5165\u3002` : `\u2715 ${escapeHtml(manifest.statement)}<br>\u51FA\u53E3\u52A8\u4F5C\u5DF2\u62E6\u622A\uFF1A${manifest.blockedEntries.length} \u4E2A\u9700\u9000\u56DE\u5305\u672A\u8FDB\u5165\u4EA4\u4ED8\u6E05\u5355\uFF1B\u53EF\u91C7\u4FE1 ${manifest.releasedPackageIds.length} \u5305\u4FDD\u6301\u53EF\u653E\u884C\u72B6\u6001\u3002`;
  toast(manifest.go ? `${manifest.title}\uFF1A\u5DF2\u751F\u6210 ${manifest.releasedPackageIds.length} \u5355\u6E05\u5355` : `${manifest.title}\uFF1A\u5B58\u5728 ${manifest.blockedEntries.length} \u4E2A\u8D8A\u754C\u6761\u76EE\uFF0C\u5DF2\u62E6\u622A`, !manifest.go);
  return manifest;
}
function exportAuditJsonl() {
  if (!state) return;
  const jsonl = auditRecordsToJsonl(state.audit);
  const blob = new Blob([jsonl], { type: "application/x-jsonlines;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `audit-${state.batch.batchId}.jsonl`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
  toast(`\u5DF2\u5BFC\u51FA ${state.audit.length} \u6761\u4E1A\u52A1\u7559\u75D5`);
}
function applyBatch(batch, batchUrl) {
  const run = runBatch(batch);
  const conclusions = buildShiftConclusions(run.decisions);
  const runId = `RUN-WEB-${(/* @__PURE__ */ new Date()).toISOString().replace(/[-:T.Z]/g, "").slice(0, 14)}`;
  const audit = buildAuditRecords(batch, run, runId, (/* @__PURE__ */ new Date()).toISOString());
  state = {
    batchUrl,
    batch,
    run,
    conclusions,
    audit,
    selectedId: batch.packages[0]?.packageId ?? "",
    runId,
    exitManifests: {},
    boardDone: false,
    announceTimer: null
  };
  markers.noteInteractive = 0;
  renderHeader();
  renderMetrics();
  renderExitBars();
  renderAuditTable();
  renderWorkbench();
  window.setTimeout(() => {
    if (typeof requestIdleCallback === "function") requestIdleCallback(renderBoard, { timeout: 1200 });
    else window.setTimeout(renderBoard, 120);
  }, 0);
  const editor = qs("#note-editor");
  if (editor.isContentEditable) {
    markers.noteInteractive = performance.now();
    document.body.dataset.noteReady = "true";
    editor.dataset.interactiveAt = String(markers.noteInteractive);
  }
}
async function loadBatch(batch) {
  const batchUrl = new URL(`./data/batch/${batch.batchId}.json`, window.location.href);
  applyBatch(batch, batchUrl);
}
function bindEvents(batchParam) {
  qs("#package-list").addEventListener("click", (event) => {
    const button = event.target.closest("button.pkg-row[data-package-id]");
    if (!button || !state) return;
    state.selectedId = button.dataset.packageId ?? "";
    renderWorkbench();
  });
  qs("#btn-rerun").addEventListener("click", () => {
    if (!state) return;
    applyBatch(state.batch, state.batchUrl);
    toast("\u5DF2\u6309\u540C\u4E00\u89C4\u5219\u91CD\u65B0\u91C7\u4FE1\u672C\u73ED\uFF0C\u9010\u5305\u7ED3\u679C\u786E\u5B9A");
  });
  qs("#btn-export-audit").addEventListener("click", exportAuditJsonl);
  qs("#btn-deliver-note").addEventListener("click", () => performExit("note-delivery"));
  qs("#btn-sync-announcement").addEventListener("click", () => performExit("announcement-sync"));
  void batchParam;
}
async function init() {
  try {
    const params = new URLSearchParams(window.location.search);
    const batchParam = params.get("batch") ?? "./data/batch/batch.json";
    const batchUrl = new URL(batchParam, window.location.href);
    const response = await fetch(batchUrl, { cache: "no-store" });
    if (!response.ok) throw new Error(`\u6279\u6B21\u8D44\u6599\u52A0\u8F7D\u5931\u8D25\uFF1A${response.status}`);
    const batch = await response.json();
    bindEvents(batchParam);
    applyBatch(batch, batchUrl);
    const api = {
      ready: true,
      batchId: batch.batchId,
      getDecisions: () => state?.run.decisions ?? [],
      getBatch: () => state.batch,
      getSelectedId: () => state?.selectedId ?? "",
      selectPackage: (id) => {
        if (!state) return;
        state.selectedId = id;
        renderWorkbench();
      },
      timedAdjudication: () => runBatch(state.batch),
      getAuditRecords: () => state?.audit ?? [],
      getAuditJsonl: () => state ? auditRecordsToJsonl(state.audit) : "",
      getConclusions: () => state.conclusions,
      performExit: (exitId) => performExit(exitId),
      getExitManifests: () => state?.exitManifests ?? {},
      verifyAgainstCriteria: (criteria) => verifyAgainstCriteria(state.batch, criteria, state.run.decisions),
      loadBatch,
      boardRendered: () => state?.boardDone ?? false
    };
    window.__DISPATCH__ = api;
    document.documentElement.dataset.appReady = "true";
  } catch (error) {
    console.error(error);
    qs("#note-editor").innerHTML = `<p class="editor-placeholder">\u6279\u6B21\u8D44\u6599\u52A0\u8F7D\u6216\u88C1\u5B9A\u5931\u8D25\uFF1A${escapeHtml(String(error))}</p>`;
    toast(`\u521D\u59CB\u5316\u5931\u8D25\uFF1A${String(error)}`, true);
  }
}
void init();
