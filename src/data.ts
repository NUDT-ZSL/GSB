import type { Exhibit, ExhibitIndex, ExhibitSummary, ImageRef } from "./types";

export interface DatasetChoice {
  name: "base" | "scale";
  rootUrl: URL;
}

export function chooseDataset(): DatasetChoice {
  const query = new URLSearchParams(location.search);
  const requested = query.get("dataset") ?? (globalThis as { __EXHIBIT_DATASET__?: string }).__EXHIBIT_DATASET__;
  const name = requested === "scale" ? "scale" : "base";
  const relative = `./data/${name}/`;
  return { name, rootUrl: new URL(relative, document.baseURI) };
}

function normalizeImage(ref: ImageRef, rootUrl: URL): ImageRef {
  return { ...ref, src: new URL(ref.src, rootUrl).href };
}

function normalizeExhibit(item: Exhibit, rootUrl: URL): Exhibit {
  return {
    ...item,
    eraTags: [...item.eraTags],
    hero: normalizeImage(item.hero, rootUrl),
    lineArt: normalizeImage(item.lineArt, rootUrl)
  };
}

export class ExhibitRepository {
  private readonly rootUrl: URL;
  private readonly fragments = new Map<string, Exhibit>();
  private readonly maxFragments = 96;

  constructor(rootUrl: URL) {
    this.rootUrl = rootUrl;
  }

  async loadIndex(): Promise<ExhibitIndex> {
    const response = await fetch(new URL("index.json", this.rootUrl), {
      cache: "no-store",
      credentials: "same-origin"
    });
    if (!response.ok) throw new Error(`Exhibit index failed: ${response.status}`);
    const index = (await response.json()) as ExhibitIndex;
    if (index.schema !== 1 || !Array.isArray(index.items) || !index.first) {
      throw new Error("Unsupported exhibit index");
    }
    const first = normalizeExhibit(index.first, this.rootUrl);
    this.remember(first);
    return { ...index, first };
  }

  async load(summary: ExhibitSummary): Promise<Exhibit> {
    const existing = this.fragments.get(summary.id);
    if (existing) return existing;
    const response = await fetch(new URL(summary.fragment, this.rootUrl), {
      cache: "force-cache",
      credentials: "same-origin"
    });
    if (!response.ok) throw new Error(`Exhibit fragment failed: ${response.status}`);
    const item = normalizeExhibit((await response.json()) as Exhibit, this.rootUrl);
    this.remember(item);
    return item;
  }

  private remember(item: Exhibit): void {
    if (this.fragments.has(item.id)) this.fragments.delete(item.id);
    this.fragments.set(item.id, item);
    if (this.fragments.size > this.maxFragments) {
      const oldest = this.fragments.keys().next().value;
      if (oldest) this.fragments.delete(oldest);
    }
  }
}
