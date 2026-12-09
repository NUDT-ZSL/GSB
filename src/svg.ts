import { escapeXml } from "./util.js";

export interface SanitizedSvg {
  svg: string;
  inner: string;
  removed: {
    scripts: number;
    foreignObjects: number;
    externalHrefs: number;
    eventHandlers: number;
    externalCssUrls: number;
  };
}

const EXTERNAL_REFERENCE =
  /(?:href|src|xlink:href)\s*=\s*["'](?:https?:|\/\/|javascript:|data:text\/html)[^"']*["']/gi;

export function sanitizeSvg(raw: string): SanitizedSvg {
  let svg = raw
    .replace(/<\?xml[\s\S]*?\?>/gi, "")
    .replace(/<!DOCTYPE[\s\S]*?>/gi, "")
    .trim();
  const removed = {
    scripts: 0,
    foreignObjects: 0,
    externalHrefs: 0,
    eventHandlers: 0,
    externalCssUrls: 0,
  };

  svg = svg.replace(/<script\b[\s\S]*?<\/script>/gi, () => {
    removed.scripts += 1;
    return "";
  });
  svg = svg.replace(/<foreignObject\b[\s\S]*?<\/foreignObject>/gi, () => {
    removed.foreignObjects += 1;
    return "";
  });
  svg = svg.replace(
    /<(?:image|use|a)\b[^>]*?(?:href|src|xlink:href)\s*=\s*["'](?:https?:|\/\/|javascript:)[^"']*["'][^>]*>\s*<\/?(?:image|use|a)>/gi,
    () => {
      removed.externalHrefs += 1;
      return "";
    },
  );
  svg = svg.replace(EXTERNAL_REFERENCE, () => {
    removed.externalHrefs += 1;
    return "";
  });
  svg = svg.replace(/\son[a-z]+\s*=\s*["'][^"']*["']/gi, () => {
    removed.eventHandlers += 1;
    return "";
  });
  svg = svg.replace(/url\(\s*["']?(?:https?:|\/\/)[^)]*\)/gi, () => {
    removed.externalCssUrls += 1;
    return "url(#removed-external)";
  });
  svg = svg.replace(/@import\s+url\([^)]*\)\s*;/gi, () => {
    removed.externalCssUrls += 1;
    return "";
  });

  return {
    svg,
    inner: extractSvgInner(svg),
    removed,
  };
}

export function extractSvgInner(svg: string): string {
  const match = svg.match(/^<svg\b[^>]*>([\s\S]*)<\/svg>\s*$/i);
  return match?.[1]?.trim() ?? svg;
}

export function applyReuseDefect(
  inner: string,
  fragmentRef: string,
  defect: string,
): string {
  if (defect === "fragment-shift") {
    const id = fragmentRef.replace(/^#/, "");
    return inner.replace(
      new RegExp(`<g\\b([^>]*\\bid="${escapeRegExp(id)}"[^>]*)>`, "i"),
      `<g$1 transform="translate(3 1)">`,
    );
  }
  if (defect === "fragment-text") {
    return inner
      .replace(/>ENTRY<\/text>/i, ">STORAGE ENTRANCE</text>")
      .replace(/>RAMP<\/text>/i, ">LONG RAMP</text>")
      .replace(/>WC<\/text>/i, ">RESTROOMS</text>");
  }
  return inner;
}

export function applyInlineDefect(inner: string, defect: string): string {
  if (defect === "inline-cascade") {
    const id = inner.match(/<g\b[^>]*\bid="([^"]+)"/i)?.[1];
    if (id) {
      return inner.replace(
        new RegExp(`<g\\b([^>]*\\bid="${escapeRegExp(id)}"[^>]*)>`, "i"),
        `<g$1 class="inline-cascade-glyph">`,
      );
    }
  }
  return inner;
}

export function wrapAsSpriteGroup(
  inner: string,
  groupId: string,
  extraAttributes = "",
): string {
  return `<g id="${escapeXml(groupId)}"${extraAttributes ? ` ${extraAttributes}` : ""}>${inner}</g>`;
}

export function makeSvgDocument(inner: string): string {
  return [
    '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300">',
    inner,
    "</svg>",
  ].join("\n");
}

export function stripGroupWrapper(inner: string): string {
  return inner
    .replace(/^<g\b[^>]*>/i, "")
    .replace(/<\/g>\s*$/i, "")
    .trim();
}

export function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
