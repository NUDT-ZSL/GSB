import type {
  ContentBlock,
  ControlBlock,
  ImageBlock,
  ListBlock,
  ListItem,
  Manuscript,
} from "./types.js";

export interface HeadingSignature {
  name: string;
  level: number;
}

export interface ListSignature {
  ordered: boolean;
  items: Array<{
    level: number;
    text: string;
    children: ListSignature[];
  }>;
}

export function expectedHeadings(manuscript: Manuscript): HeadingSignature[] {
  const headings: HeadingSignature[] = [{ name: manuscript.title, level: 1 }];
  for (const block of manuscript.blocks) {
    if (block.type === "heading") {
      headings.push({ name: block.text, level: block.level });
    }
  }
  return headings;
}

export function expectedImages(manuscript: Manuscript): ImageBlock[] {
  return manuscript.blocks.filter(
    (block): block is ImageBlock => block.type === "image",
  );
}

export function expectedControls(manuscript: Manuscript): ControlBlock[] {
  return manuscript.blocks.filter(
    (block): block is ControlBlock => block.type === "control",
  );
}

export function expectedLists(manuscript: Manuscript): ListSignature[] {
  return manuscript.blocks
    .filter((block): block is ListBlock => block.type === "list")
    .map((block) => expectedListSignature(block, 1));
}

function expectedListSignature(list: ListBlock, level: number): ListSignature {
  return {
    ordered: list.ordered,
    items: list.items.map((item) => expectedListItem(item, level)),
  };
}

function expectedListItem(item: ListItem, level: number): ListSignature["items"][number] {
  return {
    level,
    text: item.text,
    children: item.children ? expectedChildren(item.children, level + 1) : [],
  };
}

function expectedChildren(items: ListItem[], level: number): ListSignature[] {
  return [
    {
      ordered: false,
      items: items.map((item) => expectedListItem(item, level)),
    },
  ];
}

export function serializeListSignatures(signatures: ListSignature[]): string {
  return stableSignature(signatures);
}

export function stableSignature(value: unknown): string {
  return JSON.stringify(value);
}

export function allStringValues(manuscript: Manuscript): string[] {
  const values = [manuscript.id, manuscript.title, manuscript.summary];
  collectBlockStrings(manuscript.blocks, values);
  for (const link of manuscript.links) {
    values.push(link.id, link.label, link.href);
  }
  values.push(...(manuscript.hostileMarkers ?? []));
  return values;
}

function collectBlockStrings(blocks: ContentBlock[], values: string[]): void {
  for (const block of blocks) {
    values.push(block.id);
    switch (block.type) {
      case "heading":
      case "paragraph":
        values.push(block.text);
        break;
      case "image":
        values.push(block.alt, block.caption);
        break;
      case "control":
        values.push(block.label, block.description);
        break;
      case "list":
        collectListItemStrings(block.items, values);
        break;
    }
  }
}

function collectListItemStrings(items: ListItem[], values: string[]): void {
  for (const item of items) {
    values.push(item.id, item.text);
    if (item.children) {
      collectListItemStrings(item.children, values);
    }
  }
}
