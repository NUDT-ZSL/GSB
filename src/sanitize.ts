import {
  getAttribute,
  getElementId,
  normalizeSvg,
  parseSvgTags,
  type SvgAttribute,
} from "./svg.js";

const BLOCKED_PAIRED_TAGS = [
  "script",
  "style",
  "foreignObject",
  "iframe",
  "object",
  "embed",
  "link",
  "base",
  "metadata",
];

function removePairedBlocks(svg: string): string {
  let output = svg;
  for (const tag of BLOCKED_PAIRED_TAGS) {
    const pattern = new RegExp(
      `<${tag}\\b[^>]*>[\\s\\S]*?<\\/${tag}\\s*>`,
      "gi",
    );
    output = output.replace(pattern, "");
    const selfClosingPattern = new RegExp(`<${tag}\\b[^>]*?\\/\\s*>`, "gi");
    output = output.replace(selfClosingPattern, "");
  }
  return output;
}

function safeAttribute(
  attribute: SvgAttribute,
  idMap: Map<string, string>,
): SvgAttribute | undefined {
  const name = attribute.name;
  const lower = name.toLowerCase();
  if (/^on[a-z]+$/i.test(name)) {
    return undefined;
  }
  if (lower.startsWith("data-")) {
    return undefined;
  }
  if (lower === "src") {
    return undefined;
  }
  if (lower === "xmlns" || lower.startsWith("xmlns:")) {
    return undefined;
  }
  if (lower === "href" || lower === "xlink:href") {
    const value = attribute.value.trim();
    if (!value.startsWith("#")) {
      return undefined;
    }
    const target = value.slice(1);
    const mapped = idMap.get(target);
    return mapped ? { name: "href", value: `#${mapped}` } : undefined;
  }
  if (lower === "style") {
    if (
      /url\s*\(/i.test(attribute.value) ||
      /@import\b/i.test(attribute.value) ||
      /expression\s*\(/i.test(attribute.value)
    ) {
      return undefined;
    }
  }
  if (lower === "id") {
    const mapped = idMap.get(attribute.value);
    return mapped ? { name, value: mapped } : undefined;
  }
  if (/url\s*\(/i.test(attribute.value)) {
    const value = attribute.value.replace(
      /url\s*\(\s*#([^)\s]+)\s*\)/gi,
      (match, target: string) => {
        const mapped = idMap.get(target);
        return mapped ? `url(#${mapped})` : match;
      },
    );
    if (/url\s*\(\s*[^#)]/i.test(value) || /@import|expression/i.test(value)) {
      return undefined;
    }
    return { name, value };
  }
  return attribute;
}

function serializeTag(
  tagName: string,
  attributes: SvgAttribute[],
  selfClosing: boolean,
  closing: boolean,
): string {
  if (closing) {
    return `</${tagName}>`;
  }
  const serializedAttributes = attributes
    .map((attribute) =>
      attribute.value === ""
        ? attribute.name
        : `${attribute.name}="${attribute.value.replace(/"/g, "&quot;")}"`,
    )
    .join(" ");
  return `<${tagName}${serializedAttributes ? ` ${serializedAttributes}` : ""}${selfClosing ? " /" : ""}>`;
}

export function svgIdMap(
  svg: string,
  aliasFactory: (id: string) => string,
): Map<string, string> {
  const map = new Map<string, string>();
  for (const tag of parseSvgTags(normalizeSvg(svg))) {
    if (tag.closing) {
      continue;
    }
    const id = getElementId(tag);
    if (id && !map.has(id)) {
      map.set(id, aliasFactory(id));
    }
  }
  return map;
}

export function sanitizeSvg(
  rawSvg: string,
  aliasFactory: (id: string) => string,
): string {
  let svg = normalizeSvg(rawSvg)
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/<\?[\s\S]*?\?>/g, "")
    .replace(/<!DOCTYPE[\s\S]*?>/gi, "");
  svg = removePairedBlocks(svg);
  const idMap = svgIdMap(svg, aliasFactory);
  const tags = parseSvgTags(svg);
  const blocked = new Set([
    "script",
    "style",
    "foreignobject",
    "iframe",
    "object",
    "embed",
    "link",
    "base",
    "metadata",
    "image",
  ]);
  let output = "";
  let cursor = 0;
  for (const tag of tags) {
    output += svg.slice(cursor, tag.start);
    cursor = tag.end + 1;
    if (tag.closing) {
      if (!blocked.has(tag.lowerName)) {
        output += `</${tag.name}>`;
      }
      continue;
    }
    if (blocked.has(tag.lowerName)) {
      continue;
    }
    const attributes = tag.attributes
      .map((attribute) => safeAttribute(attribute, idMap))
      .filter((attribute): attribute is SvgAttribute => Boolean(attribute));
    output += serializeTag(tag.name, attributes, tag.selfClosing, false);
  }
  output += svg.slice(cursor);
  return output.replace(/<\s*>\s*<\/\s*>/g, "").trim();
}
