import { attributeLink, type LinkAttribution } from "./codec.js";
import type { MapFragment } from "./corpus.js";
import { sanitizeRichHtml, type SanitizeResult } from "./sanitize.js";

export interface ProcessedFragment {
  fragmentId: string;
  batchId: string;
  attribution: LinkAttribution;
  sanitized: SanitizeResult;
}

export function processFragment(fragment: MapFragment): ProcessedFragment {
  const attribution = attributeLink({
    linkId: `${fragment.id}:link`,
    fragmentId: fragment.id,
    sourceBatchId: fragment.batchId,
    rawHref: fragment.rawHref,
    declaredPath: fragment.declaredPath,
    declaredSheetNo: fragment.sheetNo,
    expectedDecision: fragment.expectation.decision,
    expectedScope: fragment.expectation.scope,
  });

  const sanitized = sanitizeRichHtml(
    fragment.richHtml,
    () => attribution,
    `链接已隔离：${fragment.sheetNo}`,
  );

  return {
    fragmentId: fragment.id,
    batchId: fragment.batchId,
    attribution,
    sanitized,
  };
}

export function processBatch(fragments: MapFragment[]): ProcessedFragment[] {
  return fragments.map((fragment) => processFragment(fragment));
}

export interface BaselineBatchResult {
  fragmentId: string;
  batchId: string;
  onePassHref: string;
  strippedTextLength: number;
}

function decodeOnceBaseline(rawHref: string): string {
  try {
    return decodeURIComponent(rawHref);
  } catch {
    return rawHref;
  }
}

export function processBatchBaseline(fragments: MapFragment[]): BaselineBatchResult[] {
  return fragments.map((fragment) => {
    const onePass = decodeOnceBaseline(fragment.rawHref);
    const normalized = onePass.replace(/^\/\//, "http://editor-preview-baseline.local/");
    const strippedText = fragment.richHtml
      .replace(/<!--[\s\S]*?-->/g, "")
      .replace(/<script[\s\S]*?<\/script>/gi, "")
      .replace(/<style[\s\S]*?<\/style>/gi, "")
      .replace(/on[a-z]+\s*=\s*"[^"]*"/gi, "")
      .replace(/<[^>]+>/g, "")
      .trim();
    return {
      fragmentId: fragment.id,
      batchId: fragment.batchId,
      onePassHref: normalized,
      strippedTextLength: strippedText.length,
    };
  });
}
