import {
  adjudicateMatch,
  collectTextIndex,
  renderEntryMarkup,
  type HitRender,
} from "./dom";
import type {
  AdjudicatedMatch,
  Corpus,
  MaterialEntry,
  SearchEntryResult,
  SearchResult,
  VisibilityCategory,
} from "./model";
import { findLiteralMatches } from "./search";

interface KernelHooks {
  beforeAuditRender?: () => void;
  afterAuditRender?: () => void;
}

export class SearchVisibilityKernel {
  private corpus: Corpus;
  private auditRoot: HTMLElement;
  private contents = new Map<string, HTMLElement>();
  private hooks: KernelHooks;

  constructor(
    corpus: Corpus,
    auditRoot: HTMLElement,
    hooks: KernelHooks = {},
  ) {
    this.corpus = corpus;
    this.auditRoot = auditRoot;
    this.hooks = hooks;
    this.mountAuditSurface();
  }

  getCorpus(): Corpus {
    return this.corpus;
  }

  private mountAuditSurface(): void {
    this.hooks.beforeAuditRender?.();
    this.contents.clear();
    const markup = this.corpus.entries
      .map((entry) => renderEntryMarkup(entry))
      .join("");
    this.auditRoot.innerHTML = markup;

    for (const shell of this.auditRoot.querySelectorAll<HTMLElement>(
      "[data-entry-key]",
    )) {
      const key = shell.dataset.entryKey;
      const content = shell.querySelector<HTMLElement>("[data-entry-content]");
      if (key && content) {
        this.contents.set(key, content);
      }
    }
    this.hooks.afterAuditRender?.();
  }

  replaceCorpus(corpus: Corpus): void {
    this.corpus = corpus;
    this.mountAuditSurface();
  }

  validateRenderedTexts(): {
    checked: number;
    mismatches: Array<{
      entryKey: string;
      expectedLength: number;
      actualLength: number;
    }>;
  } {
    const mismatches: Array<{
      entryKey: string;
      expectedLength: number;
      actualLength: number;
    }> = [];
    for (const entry of this.corpus.entries) {
      const content = this.contents.get(entry.key);
      if (!content) {
        mismatches.push({
          entryKey: entry.key,
          expectedLength: entry.text.length,
          actualLength: -1,
        });
        continue;
      }
      const index = collectTextIndex(content);
      if (index.text !== entry.text) {
        mismatches.push({
          entryKey: entry.key,
          expectedLength: entry.text.length,
          actualLength: index.text.length,
        });
      }
    }
    return { checked: this.corpus.entries.length, mismatches };
  }

  search(keyword: string): SearchResult {
    const hitEntries: SearchEntryResult[] = [];
    const duplicateCounts = new Map<string, number>();
    for (const entry of this.corpus.entries) {
      duplicateCounts.set(
        entry.sourceId,
        (duplicateCounts.get(entry.sourceId) ?? 0) + 1,
      );
    }

    let matchCount = 0;
    let visibleCount = 0;
    let invisibleCount = 0;
    const reasonCounts: Record<VisibilityCategory, number> = {
      "collapsed-ancestor": 0,
      "overlay-occluded": 0,
      "style-hidden": 0,
    };

    for (const entry of this.corpus.entries) {
      const rawMatches = findLiteralMatches(entry.text, keyword);
      if (rawMatches.length === 0) continue;
      const content = this.contents.get(entry.key);
      if (!content) {
        throw new Error(`Missing audit DOM for ${entry.key}`);
      }
      const textIndex = collectTextIndex(content);
      if (textIndex.text !== entry.text) {
        throw new Error(
          `Rendered text mismatch for ${entry.key}: expected ${entry.text.length}, got ${textIndex.text.length}`,
        );
      }

      const matches: AdjudicatedMatch[] = rawMatches.map((match, index) => {
        const verdict = adjudicateMatch(content, match, textIndex);
        return {
          ...match,
          id: `${entry.key}:${match.start}:${match.end}:${index}`,
          status: verdict.visible ? "visible" : "invisible",
          reason: verdict.category,
          evidence: verdict.evidence,
          location: verdict.location,
        };
      });
      const visible = matches.filter((match) => match.status === "visible").length;
      const invisible = matches.length - visible;
      for (const match of matches) {
        if (match.reason) reasonCounts[match.reason] += 1;
      }
      matchCount += matches.length;
      visibleCount += visible;
      invisibleCount += invisible;
      hitEntries.push({
        entryKey: entry.key,
        sourceId: entry.sourceId,
        revision: entry.revision,
        title: entry.title,
        duplicateId: (duplicateCounts.get(entry.sourceId) ?? 0) > 1,
        edgeCase: entry.edgeCase,
        matches,
        visibleCount: visible,
        invisibleCount: invisible,
      });
    }

    const first = this.corpus.entries[0]?.sourceId ?? "";
    const lastEntry = this.corpus.entries[this.corpus.entries.length - 1];
    return {
      keyword,
      normalizedKeyword: keyword.toLocaleLowerCase("en-US"),
      mode: "case-insensitive-non-overlapping",
      entriesScanned: this.corpus.entries.length,
      scannedRange: {
        first,
        last: lastEntry?.sourceId ?? "",
        count: this.corpus.entries.length,
      },
      hitEntries,
      hitEntryCount: hitEntries.length,
      matchCount,
      visibleCount,
      invisibleCount,
      reasonCounts,
    };
  }

  renderEntryWithHitStatus(
    entry: MaterialEntry,
    matches: AdjudicatedMatch[],
  ): string {
    const hitRenders: HitRender[] = matches.map((match) => ({
      id: match.id,
      start: match.start,
      end: match.end,
      status: match.status,
      reason: match.reason,
    }));
    return renderEntryMarkup(entry, hitRenders);
  }

  getEntryByKey(key: string): MaterialEntry | undefined {
    return this.corpus.entries.find((entry) => entry.key === key);
  }

  getAuditContent(key: string): HTMLElement | undefined {
    return this.contents.get(key);
  }
}
