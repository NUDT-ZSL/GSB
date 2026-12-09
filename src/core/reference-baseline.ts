import { Parser } from "htmlparser2";
import type { MapFragment } from "./corpus.js";

export interface ReferenceBatchResult {
  fragmentId: string;
  batchId: string;
  parsedTextLength: number;
  tagCount: number;
  linkCount: number;
  onePassHref: string;
  resolvedHost: string | null;
}

function decodeOnePass(raw: string): string {
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

function parseFragmentReference(fragment: MapFragment): ReferenceBatchResult {
  let text = "";
  let tagCount = 0;
  let linkCount = 0;
  let firstHref = "";
  let scriptDepth = 0;

  const parser = new Parser(
    {
      onopentag: (name, attributes) => {
        tagCount += 1;
        if (name === "script" || name === "style" || name === "iframe") {
          scriptDepth += 1;
        }
        if (name === "a") {
          linkCount += 1;
          if (!firstHref && attributes.href) {
            firstHref = attributes.href;
          }
        }
      },
      ontext: (value) => {
        if (scriptDepth === 0) {
          text += value;
        }
      },
      onclosetag: (name) => {
        if (name === "script" || name === "style" || name === "iframe") {
          scriptDepth = Math.max(0, scriptDepth - 1);
        }
      },
    },
    { xmlMode: false, decodeEntities: true },
  );
  parser.write(fragment.richHtml);
  parser.end();

  const onePassHref = decodeOnePass(firstHref || fragment.rawHref);
  let resolvedHost: string | null = null;
  try {
    resolvedHost = new URL(onePassHref.replace(/^\/\//, "http://editor-reference.local/"), "http://editor-reference.local/").hostname;
  } catch {
    resolvedHost = null;
  }

  return {
    fragmentId: fragment.id,
    batchId: fragment.batchId,
    parsedTextLength: text.replace(/\s+/g, "").length,
    tagCount,
    linkCount,
    onePassHref,
    resolvedHost,
  };
}

export function processReferenceBatch(fragments: MapFragment[]): ReferenceBatchResult[] {
  return fragments.map((fragment) => parseFragmentReference(fragment));
}
