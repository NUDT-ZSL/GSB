import type { HeadingSignature, ListSignature } from "./structure.js";

interface CdpValue {
  value?: unknown;
}

interface CdpProperty {
  name: string;
  value?: CdpValue;
}

export interface CdpAxNode {
  nodeId: string;
  parentId?: string;
  childIds?: string[];
  ignored?: boolean;
  role?: CdpValue;
  name?: CdpValue;
  properties?: CdpProperty[];
}

export interface AxSnapshot {
  headings: HeadingSignature[];
  images: Array<{ role: string; name: string }>;
  controls: Array<{ role: string; name: string }>;
  listOutline: string;
}

export function parseAxSnapshot(nodes: CdpAxNode[]): AxSnapshot {
  const byId = new Map(nodes.map((node) => [node.nodeId, node]));
  const count = new Set<string>();
  for (const node of nodes) {
    const role = node.role?.value;
    const childIds = node.childIds ?? [];
    for (const childId of childIds) {
      if (count.has(childId)) {
        continue;
      }
      if (!byId.has(childId)) {
        continue;
      }
      count.add(childId);
    }
  }
  const root = nodes.find(
    (node) => node.role?.value === "RootWebArea" && !count.has(node.nodeId),
  ) ?? nodes.find((node) => node.role?.value === "RootWebArea");
  if (!root) {
    return {
      headings: [],
      images: [],
      controls: [],
      listOutline: "[]",
    };
  }

  const headings: HeadingSignature[] = [];
  const images: Array<{ role: string; name: string }> = [];
  const controls: Array<{ role: string; name: string }> = [];
  const topLevelLists: ListSignature[] = [];
  const visitedLists = new Set<string>();

  const walk = (node: CdpAxNode): void => {
    const role = stringValue(node.role);
    const name = stringValue(node.name);
    if (role === "heading") {
      headings.push({ name, level: propertyNumber(node, "level") });
    } else if (role === "image") {
      images.push({ role, name });
    } else if (role === "button" || role === "checkbox" || role === "switch") {
      controls.push({ role, name });
    }
    if (role === "list" && !visitedLists.has(node.nodeId)) {
      topLevelLists.push(readList(node, byId, visitedLists, 1));
    }
    for (const childId of node.childIds ?? []) {
      const child = byId.get(childId);
      if (child) {
        walk(child);
      }
    }
  };
  walk(root);
  return {
    headings,
    images,
    controls,
    listOutline: JSON.stringify(topLevelLists),
  };
}

function readList(
  node: CdpAxNode,
  byId: Map<string, CdpAxNode>,
  visited: Set<string>,
  fallbackLevel: number,
): ListSignature {
  visited.add(node.nodeId);
  const directItems = (node.childIds ?? [])
    .map((childId) => byId.get(childId))
    .filter((child): child is CdpAxNode => Boolean(child))
    .filter((child) => stringValue(child.role) === "listitem");
  const marker = directItems
    .flatMap((item) => item.childIds ?? [])
    .map((childId) => byId.get(childId))
    .find((child) => child && stringValue(child.role) === "ListMarker");
  const markerName = marker ? stringValue(marker.name) : "";
  const ordered = /^(?:\d+[.)]|[a-z][.)]|[ivxlcdm]+[.)])/i.test(markerName.trim());
  return {
    ordered,
    items: directItems.map((item) => {
      const level = propertyNumber(item, "level") || fallbackLevel;
      const nestedLists = (item.childIds ?? [])
        .map((childId) => byId.get(childId))
        .filter((child): child is CdpAxNode => Boolean(child))
        .filter((child) => stringValue(child.role) === "list")
        .map((child) => readList(child, byId, visited, level + 1));
      return {
        level,
        text: directItemText(item, byId),
        children: nestedLists,
      };
    }),
  };
}

function directItemText(item: CdpAxNode, byId: Map<string, CdpAxNode>): string {
  const parts: string[] = [];
  const walk = (node: CdpAxNode): void => {
    const role = stringValue(node.role);
    if (role === "list" || role === "ListMarker") {
      return;
    }
    if (role === "StaticText") {
      parts.push(stringValue(node.name));
    }
    for (const childId of node.childIds ?? []) {
      const child = byId.get(childId);
      if (child) {
        walk(child);
      }
    }
  };
  for (const childId of item.childIds ?? []) {
    const child = byId.get(childId);
    if (child) {
      walk(child);
    }
  }
  return parts.join("").trim();
}

function propertyNumber(node: CdpAxNode, name: string): number {
  const property = node.properties?.find((entry) => entry.name === name);
  return typeof property?.value?.value === "number" ? property.value.value : 0;
}

function stringValue(value: CdpValue | undefined): string {
  return typeof value?.value === "string" ? value.value : "";
}
