import type { MaterialEntry, TextMatch } from "./model";

export interface FoldedText {
  folded: string;
  sourceStarts: number[];
  sourceEnds: number[];
}

export function foldForSearch(input: string): FoldedText {
  let folded = "";
  const sourceStarts: number[] = [];
  const sourceEnds: number[] = [];

  for (let index = 0; index < input.length; ) {
    const codePoint = input.codePointAt(index);
    if (codePoint === undefined) break;
    const original = String.fromCodePoint(codePoint);
    const lower = original.toLocaleLowerCase("en-US");
    for (let offset = 0; offset < lower.length; offset += 1) {
      folded += lower[offset];
      sourceStarts.push(index);
      sourceEnds.push(index + original.length);
    }
    index += original.length;
  }

  return { folded, sourceStarts, sourceEnds };
}

export function findLiteralMatches(
  text: string,
  keyword: string,
): TextMatch[] {
  if (!text || !keyword) return [];
  const directText = text.toLocaleLowerCase("en-US");
  const directKeyword = keyword.toLocaleLowerCase("en-US");
  if (
    directText.length === text.length &&
    directKeyword.length === keyword.length
  ) {
    const directMatches: TextMatch[] = [];
    let from = 0;
    while (from <= directText.length - directKeyword.length) {
      const found = directText.indexOf(directKeyword, from);
      if (found < 0) break;
      const end = found + directKeyword.length;
      directMatches.push({
        key: `${found}:${end}`,
        start: found,
        end,
        text: text.slice(found, end),
      });
      from = found + Math.max(1, directKeyword.length);
    }
    return directMatches;
  }

  const haystack = foldForSearch(text);
  const needle = foldForSearch(keyword);
  if (!needle.folded || needle.folded.length > haystack.folded.length) {
    return [];
  }

  const matches: TextMatch[] = [];
  let from = 0;
  while (from <= haystack.folded.length - needle.folded.length) {
    const found = haystack.folded.indexOf(needle.folded, from);
    if (found < 0) break;
    const foldedEnd = found + needle.folded.length - 1;
    const start = haystack.sourceStarts[found];
    const end = haystack.sourceEnds[foldedEnd];
    if (start !== undefined && end !== undefined && end > start) {
      matches.push({
        key: `${start}:${end}`,
        start,
        end,
        text: text.slice(start, end),
      });
    }
    from = found + Math.max(1, needle.folded.length);
  }
  return matches;
}

export function searchCorpus(
  entries: MaterialEntry[],
  keyword: string,
): Map<string, TextMatch[]> {
  const results = new Map<string, TextMatch[]>();
  for (const entry of entries) {
    const matches = findLiteralMatches(entry.text, keyword);
    if (matches.length > 0) results.set(entry.key, matches);
  }
  return results;
}
