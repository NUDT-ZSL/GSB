import type {
  CollisionEvidence,
  ContractName,
  CorpusFragment,
  FragmentAnalysis,
  InertSameNameEvidence,
  SanitizerSummary,
  SourceLocation
} from "./types";

const ACTIVE_TAGS = new Set(["script", "style", "iframe", "object", "embed", "base", "meta", "link"]);
const CONTROL_TAGS = new Set(["form", "fieldset", "input", "button", "select", "option", "textarea", "label"]);
const ALLOWED_TAGS = new Set([
  "a", "article", "b", "blockquote", "br", "code", "div", "em", "figcaption", "figure",
  "h2", "h3", "h4", "i", "img", "li", "ol", "p", "pre", "section", "small", "span",
  "strong", "time", "u", "ul"
]);
const SAFE_ATTRIBUTES = new Set(["alt", "class", "colspan", "datetime", "href", "rowspan", "src", "title"]);
const WINDOW_NAME_CAPABLE_TAGS = new Set(["form", "img", "object", "embed", "iframe"]);

interface RawAttributeOccurrence {
  attribute: "id" | "name";
  value: string;
  offset: number;
  tagName: string;
  excerpt: string;
  used: boolean;
}

interface ParsedCollision {
  element: Element;
  attribute: "id" | "name";
  value: string;
  tagName: string;
  depth: number;
  ancestry: string[];
  duplicate: boolean;
  nested: boolean;
}

function positionAt(source: string, offset: number, length: number): SourceLocation {
  const before = source.slice(0, offset);
  const line = before.split("\n").length;
  const lineStart = before.lastIndexOf("\n") + 1;
  return {
    offset,
    line,
    column: offset - lineStart + 1,
    excerpt: source.slice(offset, Math.min(source.length, offset + Math.min(length, 140)).valueOf())
  };
}

function collectRawAttributes(source: string): RawAttributeOccurrence[] {
  const occurrences: RawAttributeOccurrence[] = [];
  const tagPattern = /<([A-Za-z][A-Za-z0-9:_-]*)([^<>]*)>/g;
  let tagMatch: RegExpExecArray | null;
  while ((tagMatch = tagPattern.exec(source)) !== null) {
    const tagName = tagMatch[1].toLowerCase();
    const body = tagMatch[2];
    const bodyOffset = tagMatch.index + 1 + tagMatch[1].length;
    const attrPattern = /\b(id|name)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))/gi;
    let attrMatch: RegExpExecArray | null;
    while ((attrMatch = attrPattern.exec(body)) !== null) {
      const value = attrMatch[2] ?? attrMatch[3] ?? attrMatch[4] ?? "";
      const offset = bodyOffset + attrMatch.index;
      occurrences.push({
        attribute: attrMatch[1].toLowerCase() as "id" | "name",
        value,
        offset,
        tagName,
        excerpt: tagMatch[0].slice(0, 140),
        used: false
      });
    }
  }
  return occurrences;
}

function elementPath(element: Element): string[] {
  const path: string[] = [];
  let current: Element | null = element;
  while (current && current !== current.ownerDocument.body) {
    const tag = current.tagName.toLowerCase();
    const parent: Element | null = current.parentElement;
    const index = parent
      ? Array.from(parent.children).filter((child: Element) => child.tagName === current?.tagName).indexOf(current) + 1
      : 1;
    path.unshift(`${tag}:nth-of-type(${index})`);
    current = parent;
  }
  return path.slice(-8);
}

function hasAncestorWithExactIdentifier(element: Element, names: Set<string>): boolean {
  let current = element.parentElement;
  while (current) {
    if (names.has(current.id) || names.has(current.getAttribute("name") ?? "")) {
      return true;
    }
    current = current.parentElement;
  }
  return false;
}

function mechanismFor(attribute: "id" | "name", tagName: string): string {
  if (attribute === "id") return "id-shadow";
  if (tagName === "form") return "form-name-shadow";
  if (tagName === "img") return "image-name-shadow";
  if (["object", "embed", "iframe"].includes(tagName)) return "embedded-name-shadow";
  return "name-shadow";
}

function categoryFor(collision: ParsedCollision, mechanism: string): string {
  if (collision.duplicate) return "duplicate-identifier";
  if (collision.nested || collision.depth >= 3) return "nested-identifier";
  if (mechanism === "form-name-shadow") return "form-identifier";
  if (mechanism === "image-name-shadow") return "image-identifier";
  if (mechanism === "embedded-name-shadow") return "embedded-identifier";
  return "direct-identifier";
}

function canCreateWindowNamedProperty(attribute: "id" | "name", tagName: string): boolean {
  return attribute === "id" || WINDOW_NAME_CAPABLE_TAGS.has(tagName);
}

function inertCategoryFor(attribute: "id" | "name", tagName: string): string {
  if (attribute === "name" && ["input", "select", "textarea", "button"].includes(tagName)) {
    return "form-control-name-only";
  }
  if (attribute === "name" && tagName === "a") return "anchor-name-only";
  return "non-window-name";
}

function buildEvidence(
  source: string,
  collisions: ParsedCollision[],
  rawAttributes: RawAttributeOccurrence[],
  contractNames: Set<string>
): CollisionEvidence[] {
  const evidence: CollisionEvidence[] = [];
  const exactCounts = new Map<string, number>();
  for (const occurrence of rawAttributes) {
    if (contractNames.has(occurrence.value)) {
      exactCounts.set(occurrence.value, (exactCounts.get(occurrence.value) ?? 0) + 1);
    }
  }

  for (const collision of collisions) {
    const mechanism = mechanismFor(collision.attribute, collision.tagName);
    const category = categoryFor(
      { ...collision, duplicate: (exactCounts.get(collision.value) ?? 0) > 1 },
      mechanism
    );
    const raw =
      rawAttributes.find(
        (occurrence) =>
          !occurrence.used &&
          occurrence.attribute === collision.attribute &&
          occurrence.value === collision.value &&
          occurrence.tagName === collision.tagName
      ) ??
      rawAttributes.find(
        (occurrence) =>
          !occurrence.used && occurrence.attribute === collision.attribute && occurrence.value === collision.value
      );

    if (!raw) continue;
    raw.used = true;
    evidence.push({
      code: "FRAGMENT_IDENTIFIER_COLLISION",
      category,
      mechanism,
      attribute: collision.attribute,
      value: collision.value,
      tagName: collision.tagName,
      depth: collision.depth,
      ancestry: collision.ancestry,
      location: positionAt(source, raw.offset, raw.excerpt.length)
    });
    if (evidence.length >= 12) break;
  }
  return evidence;
}

function buildInertEvidence(
  source: string,
  rawAttributes: RawAttributeOccurrence[],
  contractNames: Set<string>
): InertSameNameEvidence[] {
  const evidence: InertSameNameEvidence[] = [];
  for (const occurrence of rawAttributes) {
    if (occurrence.used || !contractNames.has(occurrence.value)) continue;
    if (canCreateWindowNamedProperty(occurrence.attribute, occurrence.tagName)) continue;
    evidence.push({
      code: "INERT_SAME_NAME_IDENTIFIER",
      category: inertCategoryFor(occurrence.attribute, occurrence.tagName),
      mechanism: occurrence.attribute === "name" ? "non-window-name-attribute" : "non-window-id",
      attribute: occurrence.attribute,
      value: occurrence.value,
      tagName: occurrence.tagName,
      location: positionAt(source, occurrence.offset, occurrence.excerpt.length)
    });
    if (evidence.length >= 8) break;
  }
  return evidence;
}

function findCaseOnlyVariants(
  source: string,
  rawAttributes: RawAttributeOccurrence[],
  contractNames: Set<string>
): Array<{ attribute: string; value: string; location: SourceLocation }> {
  const lowerNames = new Set(Array.from(contractNames, (name) => name.toLowerCase()));
  return rawAttributes
    .filter((occurrence) => !contractNames.has(occurrence.value) && lowerNames.has(occurrence.value.toLowerCase()))
    .slice(0, 8)
    .map((occurrence) => ({
      attribute: occurrence.attribute,
      value: occurrence.value,
      location: positionAt(source, occurrence.offset, occurrence.excerpt.length)
    }));
}

function makeSummary(): SanitizerSummary {
  return {
    removedIdentifiers: 0,
    removedControls: 0,
    removedUnsafeNodes: 0,
    changed: false
  };
}

function isSafeLocalUrl(value: string): boolean {
  if (value.startsWith("#")) return true;
  try {
    const url = new URL(value, document.baseURI);
    return url.origin === document.location.origin;
  } catch {
    return false;
  }
}

function selectedControlText(element: Element): string {
  if (element.tagName.toLowerCase() === "option") {
    return element.textContent?.trim() ?? "";
  }
  if (element.tagName.toLowerCase() === "select") {
    const selected = element.querySelector("option[selected]") ?? element.querySelector("option");
    return selected?.textContent?.trim() ?? "";
  }
  if (element.tagName.toLowerCase() === "textarea") {
    return element.textContent?.trim() ?? "";
  }
  if (element.tagName.toLowerCase() === "button") {
    return element.textContent?.trim() ?? "";
  }
  return "";
}

function sanitizeTree(
  source: ParentNode,
  target: ParentNode,
  summary: SanitizerSummary
): void {
  for (const node of Array.from(source.childNodes)) {
    if (node.nodeType === Node.TEXT_NODE) {
      target.append(document.createTextNode(node.textContent ?? ""));
      continue;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) continue;

    const element = node as Element;
    const tag = element.tagName.toLowerCase();
    if (ACTIVE_TAGS.has(tag)) {
      summary.removedUnsafeNodes += 1;
      summary.changed = true;
      continue;
    }
    if (CONTROL_TAGS.has(tag)) {
      summary.removedControls += 1;
      summary.changed = true;
      if (["form", "fieldset", "label"].includes(tag)) {
        sanitizeTree(element, target, summary);
      } else {
        const fallback = selectedControlText(element);
        if (fallback) target.append(document.createTextNode(fallback));
      }
      continue;
    }
    if (!ALLOWED_TAGS.has(tag)) {
      sanitizeTree(element, target, summary);
      continue;
    }

    const clean = document.createElement(tag);
    for (const attribute of Array.from(element.attributes)) {
      const name = attribute.name.toLowerCase();
      if (name === "id" || name === "name") {
        summary.removedIdentifiers += 1;
        summary.changed = true;
        continue;
      }
      if (!SAFE_ATTRIBUTES.has(name) || name.startsWith("on")) continue;
      if ((name === "href" || name === "src") && !isSafeLocalUrl(attribute.value)) {
        summary.changed = true;
        continue;
      }
      clean.setAttribute(name, attribute.value);
    }

    if (tag === "a") {
      clean.setAttribute("rel", "noopener");
    }
    if (tag === "img") {
      clean.setAttribute("loading", "lazy");
    }
    target.append(clean);
    sanitizeTree(element, clean, summary);
  }
}

export function sanitizeFragment(sourceHtml: string): { html: string; summary: SanitizerSummary } {
  const template = document.createElement("template");
  template.innerHTML = sourceHtml;
  const output = document.createDocumentFragment();
  const summary = makeSummary();
  sanitizeTree(template.content, output, summary);
  const container = document.createElement("div");
  container.append(output);
  return { html: container.innerHTML, summary };
}

export function analyzeFragment(fragment: CorpusFragment, contract: ContractName[]): FragmentAnalysis {
  const started = performance.now();
  const source = fragment.html;
  const contractNames = new Set(contract.map((entry) => entry.name));
  const rawAttributes = collectRawAttributes(source);
  const parsedCollisions: ParsedCollision[] = [];

  for (const element of Array.from(document.querySelectorAll("#analysis-template"))) {
    element.remove();
  }
  const template = document.createElement("template");
  template.id = "analysis-template";
  template.innerHTML = source;
  document.body.append(template);

  const parsedElements = Array.from(template.content.querySelectorAll("*"));
  for (const element of parsedElements) {
    const ancestry = elementPath(element);
    for (const attributeName of ["id", "name"] as const) {
      const value = element.getAttribute(attributeName);
      if (!value || !contractNames.has(value)) continue;
      if (!canCreateWindowNamedProperty(attributeName, element.tagName.toLowerCase())) continue;
      parsedCollisions.push({
        element,
        attribute: attributeName,
        value,
        tagName: element.tagName.toLowerCase(),
        depth: ancestry.length,
        ancestry,
        duplicate: false,
        nested: hasAncestorWithExactIdentifier(element, contractNames)
      });
    }
  }
  template.remove();

  const evidence = buildEvidence(source, parsedCollisions, rawAttributes, contractNames);
  const inertSameName = buildInertEvidence(source, rawAttributes, contractNames);
  const caseOnlyVariants = findCaseOnlyVariants(source, rawAttributes, contractNames);
  const sanitized = sanitizeFragment(source);
  const verdict = evidence.length > 0 ? "collision" : "none";
  const finalStatus = verdict === "collision" ? "rejected" : sanitized.summary.changed ? "downgraded" : "accepted";

  return {
    fragmentId: fragment.id,
    verdict,
    finalStatus,
    collisionCategories: Array.from(new Set(evidence.map((item) => item.category))),
    evidence,
    inertSameName,
    caseOnlyVariants,
    sanitizer: sanitized.summary,
    sanitizedHtml: finalStatus === "rejected" ? "" : sanitized.html,
    processingMs: Math.round((performance.now() - started) * 100) / 100
  };
}
