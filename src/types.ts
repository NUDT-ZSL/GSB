export type TextRunBaseline = "normal" | "super" | "sub";

export interface TextRun {
  text: string;
  baseline?: TextRunBaseline;
}

export interface TextBlock {
  id: string;
  kind: "heading" | "formula" | "body" | "footnote";
  x: number;
  y: number;
  width: number;
  height: number;
  fontSize: number;
  lineHeight: number;
  scale?: number;
  runs: TextRun[];
}

export interface FragmentAnchor {
  id: string;
  target: string;
  label: string;
}

export interface PosterFragment {
  id: string;
  title: string;
  svg: string;
  blocks: TextBlock[];
  anchors: FragmentAnchor[];
}

export type IssueCategory =
  | "svg-reference-out-of-bounds"
  | "transform-stack-anomaly"
  | "text-block-overlap"
  | "anchor-target-missing"
  | "external-resource-reference"
  | "active-content";

export interface IssueLocation {
  part: "svg" | "text" | "anchor";
  location: string;
  elementIndex?: number;
}

export interface StructuralIssue {
  category: IssueCategory;
  location: IssueLocation;
  detail: string;
  repair: string;
}

export interface HierarchyDecision {
  status: "coherent" | "quarantined";
  root: "poster-fragment";
  chain: ["svg", "text-blocks", "anchors"];
  counts: {
    svgElements: number;
    textBlocks: number;
    anchors: number;
  };
  brokenParts: Array<"svg" | "text" | "anchor">;
}

export interface FragmentDecision {
  fragmentId: string;
  verdict: "release" | "reject";
  hierarchy: HierarchyDecision;
  issues: StructuralIssue[];
  evidenceCount: number;
}

export interface ReferenceIssue {
  category: IssueCategory;
  location: string;
}

export interface ReferenceDecision {
  fragmentId: string;
  verdict: "release" | "reject";
  hierarchyStatus: "coherent" | "quarantined";
  issues: ReferenceIssue[];
}

export interface CorpusFileManifest {
  path: string;
  sha256: string;
  bytes: number;
  fragments: number;
}

export interface ReferenceFileManifest {
  path: string;
  sha256: string;
  bytes: number;
  decisions: number;
}

export interface PublicFileManifest {
  url: string;
  path: string;
  sha256: string;
  bytes: number;
}

export interface PathScope {
  pattern: string;
  scope: "public-shared" | "internal-only" | "forbidden";
  coverage: string;
  basis: string;
}
