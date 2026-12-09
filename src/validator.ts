import {
  IDENTITY_MATRIX,
  extractViewBox,
  getAttribute,
  getElementId,
  intersectBoxes,
  matrixScale,
  multiplyMatrix,
  normalizeSvg,
  parseSvgTags,
  parseTransform,
  transformedElementBox,
  type Matrix,
  type SvgTag,
} from "./svg.js";
import type {
  FragmentDecision,
  IssueCategory,
  IssueLocation,
  PosterFragment,
  ReferenceDecision,
  StructuralIssue,
  TextBlock,
} from "./types.js";
import { compareStrings, normalizeLocation } from "./util.js";

interface StackFrame {
  tag: SvgTag;
  matrix: Matrix;
  transformDepth: number;
  definitionDepth: number;
}

const DRAWABLE_TAGS = new Set([
  "path",
  "rect",
  "circle",
  "ellipse",
  "line",
  "polygon",
  "polyline",
  "text",
  "use",
]);

const DEFINITION_TAGS = new Set([
  "defs",
  "clipPath",
  "mask",
  "pattern",
  "symbol",
]);

const ACTIVE_TAGS = new Set(["script", "iframe", "object", "embed"]);

function issueLocation(
  part: IssueLocation["part"],
  location: string,
  elementIndex?: number,
): IssueLocation {
  return { part, location, ...(elementIndex ? { elementIndex } : {}) };
}

function svgLocation(tag: SvgTag, fallback: string): string {
  return `svg:${getElementId(tag) ?? fallback}`;
}

function makeIssue(
  category: IssueCategory,
  location: IssueLocation,
  detail: string,
  repair: string,
): StructuralIssue {
  return { category, location, detail, repair };
}

function scaledBlockBox(block: TextBlock): {
  x: number;
  y: number;
  width: number;
  height: number;
} {
  const scale = block.scale ?? 1;
  return {
    x: block.x,
    y: block.y,
    width: block.width * scale,
    height: block.height * scale,
  };
}

function attributeValue(tag: SvgTag, names: string[]): string | undefined {
  return getAttribute(tag, ...names);
}

function firstExternalValue(tag: SvgTag): {
  attribute: string;
  value: string;
} | undefined {
  for (const attribute of tag.attributes) {
    const name = attribute.name.toLowerCase();
    const value = attribute.value.trim();
    if (name === "href" || name === "xlink:href" || name === "src") {
      if (value && !value.startsWith("#")) {
        return { attribute: attribute.name, value };
      }
    }
    if (name === "style") {
      if (
        /url\s*\(\s*(?:['"]?\s*)?(?:https?:|ftp:|file:|\/\/|\.\.?\/)/i.test(
          value,
        ) ||
        /@import\b/i.test(value)
      ) {
        return { attribute: attribute.name, value };
      }
      if (/expression\s*\(/i.test(value)) {
        return { attribute: attribute.name, value };
      }
    }
  }
  return undefined;
}

function firstEventAttribute(tag: SvgTag): string | undefined {
  return tag.attributes.find((attribute) =>
    /^on[a-z]+$/i.test(attribute.name),
  )?.name;
}

function collectSvgFacts(normalizedSvg: string): {
  tags: SvgTag[];
  ids: Set<string>;
  viewBox: ReturnType<typeof extractViewBox>;
  drawableCount: number;
} {
  const tags = parseSvgTags(normalizedSvg);
  const ids = new Set<string>();
  let drawableCount = 0;
  for (const tag of tags) {
    if (tag.closing) {
      continue;
    }
    const id = getElementId(tag);
    if (id) {
      ids.add(id);
    }
    if (DRAWABLE_TAGS.has(tag.lowerName)) {
      drawableCount += 1;
    }
  }
  return { tags, ids, viewBox: extractViewBox(normalizedSvg), drawableCount };
}

function svgIssues(
  fragment: PosterFragment,
  knownTargets: Set<string>,
): {
  issues: StructuralIssue[];
  drawableCount: number;
} {
  const normalizedSvg = normalizeSvg(fragment.svg);
  const facts = collectSvgFacts(normalizedSvg);
  const issues: StructuralIssue[] = [];
  const emitted = new Set<string>();
  const stack: StackFrame[] = [
    {
      tag: facts.tags.find((tag) => tag.lowerName === "svg") ?? facts.tags[0]!,
      matrix: [...IDENTITY_MATRIX],
      transformDepth: 0,
      definitionDepth: 0,
    },
  ];
  let transformAnomalyEmitted = false;

  const emit = (issue: StructuralIssue): void => {
    const key = `${issue.category}:${issue.location.location}`;
    if (!emitted.has(key)) {
      emitted.add(key);
      issues.push(issue);
    }
  };

  for (const tag of facts.tags) {
    if (!tag.lowerName) {
      continue;
    }
    if (tag.closing) {
      while (stack.length > 1) {
        const popped = stack.pop();
        if (popped?.tag.lowerName === tag.lowerName) {
          break;
        }
      }
      continue;
    }

    const parent = stack.at(-1) ?? {
      tag,
      matrix: IDENTITY_MATRIX,
      transformDepth: 0,
      definitionDepth: 0,
    };
    const ownTransform = attributeValue(tag, ["transform"]);
    const ownMatrix = parseTransform(ownTransform);
    const effectiveMatrix = multiplyMatrix(parent.matrix, ownMatrix);
    const isGroup = tag.lowerName === "g";
    const transformDepth =
      parent.transformDepth + (ownTransform ? 1 : 0);
    const isDefinition = DEFINITION_TAGS.has(tag.lowerName);
    const definitionDepth =
      parent.definitionDepth + (isDefinition ? 1 : 0);
    const fallback = `element-${tag.elementIndex}`;

    const eventAttribute = firstEventAttribute(tag);
    if (eventAttribute) {
      emit(
        makeIssue(
          "active-content",
          issueLocation("svg", svgLocation(tag, fallback), tag.elementIndex),
          `Event-handler attribute ${eventAttribute} can execute while rendering.`,
          "Remove the event-handler attribute and keep presentation in static markup.",
        ),
      );
    }

    if (ACTIVE_TAGS.has(tag.lowerName)) {
      emit(
        makeIssue(
          "active-content",
          issueLocation("svg", svgLocation(tag, fallback), tag.elementIndex),
          `Active element <${tag.name}> is not permitted in a shared fragment.`,
          `Remove <${tag.name}> and render the intended artwork as inert SVG geometry.`,
        ),
      );
    }

    const external = firstExternalValue(tag);
    if (external) {
      emit(
        makeIssue(
          "external-resource-reference",
          issueLocation("svg", svgLocation(tag, fallback), tag.elementIndex),
          `Attribute ${external.attribute} references a non-fragment resource: ${external.value.slice(0, 160)}`,
          "Inline the resource or replace the reference with a local fragment identifier.",
        ),
      );
    }

    const reference = attributeValue(tag, ["href", "xlink:href"]);
    if (reference?.startsWith("#")) {
      const target = normalizeLocation(reference);
      if (!facts.ids.has(target)) {
        emit(
          makeIssue(
            "svg-reference-out-of-bounds",
            issueLocation("svg", svgLocation(tag, fallback), tag.elementIndex),
            `Reference #${target} has no matching SVG element.`,
            "Point the reference at an element inside this fragment or inline the referenced geometry.",
          ),
        );
      }
    }

    if (isGroup && !transformAnomalyEmitted && transformDepth >= 5) {
      emit(
        makeIssue(
          "transform-stack-anomaly",
          issueLocation("svg", svgLocation(tag, fallback), tag.elementIndex),
          `A chain of ${transformDepth} nested transforms exceeds the stable nesting limit of 4.`,
          "Flatten repeated group transforms into one explicit matrix and re-check the resulting bounds.",
        ),
      );
      transformAnomalyEmitted = true;
    }

    if (
      !transformAnomalyEmitted &&
      (matrixScale(effectiveMatrix) > 3 ||
        Math.abs(
          effectiveMatrix[0] * effectiveMatrix[3] -
            effectiveMatrix[1] * effectiveMatrix[2],
        ) < 0.001)
    ) {
      emit(
        makeIssue(
          "transform-stack-anomaly",
          issueLocation("svg", svgLocation(tag, fallback), tag.elementIndex),
          "Cumulative transform scale or determinant is outside the safe rendering range.",
          "Reduce or flatten the transform chain and verify the element against the viewBox.",
        ),
      );
      transformAnomalyEmitted = true;
    }

    if (
      DRAWABLE_TAGS.has(tag.lowerName) &&
      definitionDepth === 0 &&
      !ACTIVE_TAGS.has(tag.lowerName)
    ) {
      const box = transformedElementBox(tag, effectiveMatrix);
      if (box) {
        const tolerance = 1;
        const outOfBounds =
          box.x < facts.viewBox.x - tolerance ||
          box.y < facts.viewBox.y - tolerance ||
          box.x + box.width > facts.viewBox.x + facts.viewBox.width + tolerance ||
          box.y + box.height > facts.viewBox.y + facts.viewBox.height + tolerance;
        if (outOfBounds) {
          emit(
            makeIssue(
              "svg-reference-out-of-bounds",
              issueLocation("svg", svgLocation(tag, fallback), tag.elementIndex),
              `Rendered bounds ${box.x.toFixed(1)},${box.y.toFixed(1)} ${box.width.toFixed(1)}x${box.height.toFixed(1)} exceed viewBox ${facts.viewBox.x},${facts.viewBox.y} ${facts.viewBox.width}x${facts.viewBox.height}.`,
              "Move or resize the element, or expand the viewBox so the complete drawn bounds remain visible.",
            ),
          );
        }
      }
    }

    if (!tag.selfClosing) {
      stack.push({
        tag,
        matrix: effectiveMatrix,
        transformDepth,
        definitionDepth,
      });
    }
  }

  const textIssues: StructuralIssue[] = [];
  for (let leftIndex = 0; leftIndex < fragment.blocks.length; leftIndex += 1) {
    const left = fragment.blocks[leftIndex]!;
    for (
      let rightIndex = leftIndex + 1;
      rightIndex < fragment.blocks.length;
      rightIndex += 1
    ) {
      const right = fragment.blocks[rightIndex]!;
      const overlap = intersectBoxes(scaledBlockBox(left), scaledBlockBox(right));
      if (
        overlap &&
        overlap.width > 0.2 &&
        overlap.height > 0.2
      ) {
        const locations = [`text:${left.id}`, `text:${right.id}`].sort(
          compareStrings,
        );
        textIssues.push(
          makeIssue(
            "text-block-overlap",
            issueLocation("text", locations.join(",")),
            `Text blocks ${left.id} and ${right.id} overlap by ${overlap.width.toFixed(1)}x${overlap.height.toFixed(1)} px.`,
            "Reflow the two blocks (including formula baseline runs and footnote space) so their final boxes do not intersect.",
          ),
        );
      }
    }
  }
  issues.push(...textIssues);

  for (const anchor of fragment.anchors) {
    if (!anchor.target || !knownTargets.has(anchor.target)) {
      issues.push(
        makeIssue(
          "anchor-target-missing",
          issueLocation("anchor", `anchor:${anchor.id}`),
          `Anchor ${anchor.id} targets ${anchor.target || "<empty>"}, which is absent from the current corpus.`,
          "Retarget the anchor to an existing fragment, block, or anchor in the current release.",
        ),
      );
    }
  }

  issues.sort((left, right) => {
    const categoryOrder = compareStrings(left.category, right.category);
    return categoryOrder !== 0
      ? categoryOrder
      : compareStrings(left.location.location, right.location.location);
  });

  return { issues, drawableCount: facts.drawableCount };
}

export function buildTargetRegistry(
  fragments: PosterFragment[],
): Set<string> {
  const targets = new Set<string>();
  for (const fragment of fragments) {
    targets.add(fragment.id);
    for (const block of fragment.blocks) {
      targets.add(block.id);
    }
    for (const anchor of fragment.anchors) {
      targets.add(anchor.id);
    }
  }
  return targets;
}

export function analyzeFragment(
  fragment: PosterFragment,
  knownTargets: Set<string>,
): FragmentDecision {
  const { issues, drawableCount } = svgIssues(fragment, knownTargets);
  const brokenParts = [
    ...new Set(issues.map((issue) => issue.location.part)),
  ] as Array<"svg" | "text" | "anchor">;
  const verdict: FragmentDecision["verdict"] =
    issues.length === 0 ? "release" : "reject";
  return {
    fragmentId: fragment.id,
    verdict,
    hierarchy: {
      status: verdict === "release" ? "coherent" : "quarantined",
      root: "poster-fragment",
      chain: ["svg", "text-blocks", "anchors"],
      counts: {
        svgElements: drawableCount,
        textBlocks: fragment.blocks.length,
        anchors: fragment.anchors.length,
      },
      brokenParts,
    },
    issues,
    evidenceCount: issues.length,
  };
}

export function analyzeCorpus(
  fragments: PosterFragment[],
): FragmentDecision[] {
  const knownTargets = buildTargetRegistry(fragments);
  return fragments.map((fragment) => analyzeFragment(fragment, knownTargets));
}

export function canonicalReference(
  decision: FragmentDecision,
): ReferenceDecision {
  return {
    fragmentId: decision.fragmentId,
    verdict: decision.verdict,
    hierarchyStatus: decision.hierarchy.status,
    issues: decision.issues
      .map((issue) => ({
        category: issue.category,
        location: issue.location.location,
      }))
      .sort((left, right) => {
        const categoryOrder = compareStrings(left.category, right.category);
        return categoryOrder !== 0
          ? categoryOrder
          : compareStrings(left.location, right.location);
      }),
  };
}

export interface ReferenceDiff {
  fragmentId: string;
  expected: ReferenceDecision;
  actual: ReferenceDecision;
}

export function compareReferences(
  actual: FragmentDecision[],
  expected: ReferenceDecision[],
): {
  differences: ReferenceDiff[];
  comparedFragments: number;
} {
  const actualById = new Map(actual.map((decision) => [decision.fragmentId, decision]));
  const expectedById = new Map(
    expected.map((decision) => [decision.fragmentId, decision]),
  );
  const fragmentIds = [
    ...new Set([...actualById.keys(), ...expectedById.keys()]),
  ].sort(compareStrings);
  const differences: ReferenceDiff[] = [];
  for (const fragmentId of fragmentIds) {
    const actualDecision = actualById.get(fragmentId);
    const expectedDecision = expectedById.get(fragmentId);
    if (!actualDecision || !expectedDecision) {
      differences.push({
        fragmentId,
        expected: expectedDecision ?? {
          fragmentId,
          verdict: "reject",
          hierarchyStatus: "quarantined",
          issues: [],
        },
        actual: actualDecision
          ? canonicalReference(actualDecision)
          : {
              fragmentId,
              verdict: "reject",
              hierarchyStatus: "quarantined",
              issues: [],
            },
      });
      continue;
    }
    const actualCanonical = canonicalReference(actualDecision);
    const expectedCanonical: ReferenceDecision = {
      ...expectedDecision,
      issues: [...expectedDecision.issues].sort((left, right) => {
        const categoryOrder = compareStrings(left.category, right.category);
        return categoryOrder !== 0
          ? categoryOrder
          : compareStrings(left.location, right.location);
      }),
    };
    if (JSON.stringify(actualCanonical) !== JSON.stringify(expectedCanonical)) {
      differences.push({
        fragmentId,
        expected: expectedCanonical,
        actual: actualCanonical,
      });
    }
  }
  return { differences, comparedFragments: fragmentIds.length };
}
