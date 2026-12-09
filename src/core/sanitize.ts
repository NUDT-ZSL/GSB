import type { LinkAttribution } from "./codec.js";
import { decodeHtmlEntitiesOnce } from "./codec.js";

export type LinkResolver = (rawHref: string) => LinkAttribution | null;

export interface SanitizeResult {
  html: string;
  text: string;
  link: LinkAttribution | null;
  removedTags: string[];
  removedAttributes: string[];
  replacedLink: boolean;
}

const ALLOWED_TAGS = new Set([
  "a",
  "b",
  "br",
  "code",
  "div",
  "em",
  "i",
  "mark",
  "p",
  "small",
  "span",
  "strong",
  "u",
]);

const RAW_CONTENT_TAGS = new Set(["script", "style", "iframe", "object", "embed", "svg", "math", "noscript", "template"]);
const VOID_TAGS = new Set(["br", "img", "hr", "input", "meta", "link", "source", "area", "base", "col", "embed", "track", "wbr"]);
const ALLOWED_STYLE_PROPERTIES = new Set([
  "color",
  "background-color",
  "font-weight",
  "font-style",
  "text-decoration",
  "letter-spacing",
  "line-height",
]);
const SAFE_STYLE_VALUE = /^[a-z0-9#%.,()\s-]+$/i;

interface TagToken {
  kind: "tag";
  raw: string;
  name: string;
  closing: boolean;
  selfClosing: boolean;
  attributes: Array<{ name: string; value: string }>;
}

interface TextToken {
  kind: "text";
  raw: string;
}

type Token = TagToken | TextToken;

function decodeEntitiesDeep(input: string): string {
  let current = input;
  for (let i = 0; i < 8; i += 1) {
    const next = decodeHtmlEntitiesOnce(current);
    if (next === current) {
      return current;
    }
    current = next;
  }
  return current;
}

export function escapeHtmlText(input: string): string {
  const hasEntity = /&(?:#x[0-9a-fA-F]+|#\d+|[a-zA-Z][a-zA-Z0-9]{1,20});?/.test(input);
  const decoded = hasEntity ? decodeEntitiesDeep(input) : input;
  return decoded.replace(/[&<>"']/g, (character) => {
    switch (character) {
      case "&":
        return "&amp;";
      case "<":
        return "&lt;";
      case ">":
        return "&gt;";
      case '"':
        return "&quot;";
      default:
        return "&#39;";
    }
  });
}

function readTagName(raw: string): string {
  const match = raw.match(/^<\/?\s*([a-zA-Z][a-zA-Z0-9-]*)/);
  return match?.[1]?.toLowerCase() ?? "";
}

function parseAttributes(raw: string): Array<{ name: string; value: string }> {
  const attributes: Array<{ name: string; value: string }> = [];
  const pattern = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(raw)) !== null) {
    const name = match[1]!.toLowerCase();
    const value = match[2] ?? match[3] ?? match[4] ?? "";
    if (name === "xmlns" || name.startsWith("xmlns:")) {
      continue;
    }
    attributes.push({ name, value });
  }
  return attributes;
}

function tokenizeHtml(input: string): Token[] {
  const tokens: Token[] = [];
  let index = 0;
  while (index < input.length) {
    const nextTag = input.indexOf("<", index);
    if (nextTag === -1) {
      tokens.push({ kind: "text", raw: input.slice(index) });
      break;
    }
    if (nextTag > index) {
      tokens.push({ kind: "text", raw: input.slice(index, nextTag) });
    }

    if (input.startsWith("<!--", nextTag)) {
      const end = input.indexOf("-->", nextTag + 4);
      const stop = end === -1 ? input.length : end + 3;
      index = stop;
      continue;
    }

    let quote: string | null = null;
    let end = nextTag + 1;
    while (end < input.length) {
      const char = input[end]!;
      if (quote) {
        if (char === quote) {
          quote = null;
        }
      } else if (char === '"' || char === "'") {
        quote = char;
      } else if (char === ">") {
        end += 1;
        break;
      }
      end += 1;
    }
    const rawTag = input.slice(nextTag, end);
    const name = readTagName(rawTag);
    if (!name) {
      tokens.push({ kind: "text", raw: rawTag });
    } else {
      tokens.push({
        kind: "tag",
        raw: rawTag,
        name,
        closing: /^<\//.test(rawTag),
        selfClosing: /\/>\s*$/.test(rawTag),
        attributes: parseAttributes(
          rawTag
            .replace(/^<\/?\s*[a-zA-Z][a-zA-Z0-9-]*/, "")
            .replace(/\/?>\s*$/, ""),
        ),
      });
    }
    index = end;
  }
  return tokens;
}

function sanitizeStyle(value: string): string | null {
  const declarations = value
    .split(";")
    .map((item) => item.trim())
    .filter(Boolean)
    .map((declaration) => {
      const separator = declaration.indexOf(":");
      if (separator === -1) {
        return null;
      }
      const property = declaration.slice(0, separator).trim().toLowerCase();
      const candidate = declaration.slice(separator + 1).trim().toLowerCase();
      if (!ALLOWED_STYLE_PROPERTIES.has(property)) {
        return null;
      }
      if (/url\(|expression|javascript|vbscript|data:|[{}<>]/.test(candidate)) {
        return null;
      }
      if (!SAFE_STYLE_VALUE.test(candidate)) {
        return null;
      }
      return `${property}: ${candidate}`;
    })
    .filter((item): item is string => Boolean(item));
  return declarations.length > 0 ? declarations.join("; ") : null;
}

function sanitizeClass(value: string): string {
  return Array.from(new Set(value.match(/[A-Za-z0-9_-]+/g) ?? [])).join(" ");
}

function safeAttributes(tag: TagToken): Array<{ name: string; value: string }> {
  const result: Array<{ name: string; value: string }> = [];
  for (const attribute of tag.attributes) {
    if (attribute.name.startsWith("on")) {
      continue;
    }
    if (attribute.name === "class") {
      const value = sanitizeClass(attribute.value);
      if (value) {
        result.push({ name: "class", value });
      }
      continue;
    }
    if (attribute.name === "style") {
      const value = sanitizeStyle(attribute.value);
      if (value) {
        result.push({ name: "style", value });
      }
      continue;
    }
    if (attribute.name === "id" && /^[A-Za-z][A-Za-z0-9_-]*$/.test(attribute.value)) {
      result.push(attribute);
    }
    if (attribute.name === "lang" && /^[a-z]{2}(-[A-Za-z0-9]+)?$/i.test(attribute.value)) {
      result.push(attribute);
    }
  }
  return result;
}

function renderOpenTag(tag: TagToken, attributes: Array<{ name: string; value: string }>): string {
  const attrText = attributes
    .map((attribute) => ` ${attribute.name}="${escapeHtmlText(attribute.value)}"`)
    .join("");
  return `<${tag.name}${attrText}${tag.selfClosing ? " />" : ""}>`;
}

export function extractVisibleText(html: string): string {
  return decodeEntitiesDeep(html.replace(/<[^>]*>/g, "")).replace(/\s+/g, " ").trim();
}

export function sanitizeRichHtml(
  input: string,
  resolveLink?: LinkResolver,
  replacementText = "图幅链接已隔离",
): SanitizeResult {
  const tokens = tokenizeHtml(input);
  const output: string[] = [];
  const removedTags: string[] = [];
  const removedAttributes: string[] = [];
  let resolvedLink: LinkAttribution | null = null;
  let replacedLink = false;
  let suppressedRawTag: string | null = null;
  let quarantinedAnchorDepth = 0;
  let safeAnchorDepth = 0;

  for (const token of tokens) {
    if (token.kind === "text") {
      if (!suppressedRawTag && quarantinedAnchorDepth === 0) {
        output.push(escapeHtmlText(token.raw));
      }
      continue;
    }

    if (suppressedRawTag) {
      if (token.name === suppressedRawTag && token.closing) {
        suppressedRawTag = null;
      }
      continue;
    }

    if (quarantinedAnchorDepth > 0) {
      if (token.name === "a" && token.closing) {
        quarantinedAnchorDepth -= 1;
        if (quarantinedAnchorDepth === 0) {
          output.push(
            `<span class="link-quarantine" data-replacement="quarantined-link" role="note">${escapeHtmlText(replacementText)}</span>`,
          );
        }
      }
      continue;
    }

    if (token.name === "a" && !token.closing) {
      const hrefAttribute = token.attributes.find((attribute) => attribute.name === "href");
      const attribution = hrefAttribute && resolveLink ? resolveLink(hrefAttribute.value) : null;
      resolvedLink = attribution;
      const safeHref = attribution?.decision === "release" ? attribution.canonicalHref : null;
      if (safeHref && attribution) {
        safeAnchorDepth += 1;
        const classValue = sanitizeClass(
          ["map-link", ...(token.attributes.find((a) => a.name === "class")?.value.split(/\s+/) ?? [])].join(" "),
        );
        output.push(
          `<a class="${escapeHtmlText(classValue)}" href="${escapeHtmlText(safeHref)}" target="_blank" rel="noopener noreferrer" data-link-id="${escapeHtmlText(attribution.linkId)}" data-source-batch="${escapeHtmlText(attribution.sourceBatchId)}" data-decode-rounds="${attribution.decode.decodeRounds}">`,
        );
      } else {
        replacedLink = true;
        quarantinedAnchorDepth += 1;
        removedTags.push("a[unsafe-link]");
      }
      for (const attribute of token.attributes) {
        if (attribute.name !== "href" && !["class", "style"].includes(attribute.name)) {
          removedAttributes.push(`${token.name}[${attribute.name}]`);
        }
        if (attribute.name.startsWith("on")) {
          removedAttributes.push(`${token.name}[${attribute.name}]`);
        }
      }
      continue;
    }

    if (token.name === "a" && token.closing) {
      if (safeAnchorDepth > 0) {
        safeAnchorDepth -= 1;
        output.push("</a>");
      }
      continue;
    }

    if (RAW_CONTENT_TAGS.has(token.name)) {
      removedTags.push(token.name);
      if (!token.closing && !token.selfClosing) {
        suppressedRawTag = token.name;
      }
      continue;
    }

    if (!ALLOWED_TAGS.has(token.name)) {
      removedTags.push(token.name);
      if (!token.closing && !VOID_TAGS.has(token.name) && !token.selfClosing) {
        suppressedRawTag = token.name;
      }
      continue;
    }

    const safeAttributesList = safeAttributes(token);
    if (safeAttributesList.length !== token.attributes.length) {
      for (const attribute of token.attributes) {
        if (
          !safeAttributesList.some((safe) => safe.name === attribute.name && safe.value === attribute.value)
        ) {
          removedAttributes.push(`${token.name}[${attribute.name}]`);
        }
      }
    }

    if (token.closing) {
      output.push(`</${token.name}>`);
    } else if (VOID_TAGS.has(token.name) || token.selfClosing) {
      output.push(renderOpenTag(token, safeAttributesList));
    } else {
      output.push(renderOpenTag(token, safeAttributesList));
    }
  }

  return {
    html: output.join(""),
    text: extractVisibleText(output.join("")),
    link: resolvedLink,
    removedTags: Array.from(new Set(removedTags)),
    removedAttributes: Array.from(new Set(removedAttributes)),
    replacedLink,
  };
}
