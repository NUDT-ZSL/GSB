import { stableFingerprint } from './location.js';
import {
  imageAltsOf,
  linkTargetsOf,
  renderPlacement,
  resolveOptions,
  sanitizeFragment,
  verdictFromIssues,
  visibleTextOf,
  type SanitizeOptions,
} from './sanitize.js';
import type {
  AdjudicationResult,
  FragmentSource,
  Placement,
  PlacementResult,
  Verdict,
} from './types.js';

const PLACEMENTS: Placement[] = ['editor', 'entry', 'embed'];

export function adjudicateFragment(
  fragment: FragmentSource,
  options: SanitizeOptions = {},
): AdjudicationResult {
  const resolved = resolveOptions(options);
  const sanitized = sanitizeFragment(fragment.text, options);
  const verdict: Verdict = verdictFromIssues(sanitized.issues);
  const placements = {} as Record<Placement, PlacementResult>;

  for (const placement of PLACEMENTS) {
    const rendered = renderPlacement(sanitized.root, placement, resolved, verdict);
    placements[placement] = {
      placement,
      applicable: rendered.applicable,
      reason: rendered.reason,
      root: rendered.root,
      visibleText: visibleTextOf(rendered.root),
      imageAlts: imageAltsOf(rendered.root),
      linkTargets: linkTargetsOf(rendered.root),
      maxDepth: rendered.maxDepth,
      depthLimit: placement === 'editor' ? resolved.editorMaxDepth : placement === 'entry' ? resolved.entryMaxDepth : resolved.embedMaxDepth,
      flattened: rendered.flattened,
    };
  }

  const fingerprint = stableFingerprint([
    fragment.id,
    fragment.text,
    verdict,
    sanitized.issues.map((issue) => `${issue.code}:${issue.location.offsetStart}:${issue.severity}`).join(','),
    sanitized.maxDepth,
  ].join('\u0000'));

  return {
    id: fragment.id,
    verdict,
    issues: sanitized.issues,
    canonical: placements.editor,
    placements,
    maxDepth: sanitized.maxDepth,
    fingerprint,
  };
}

export function adjudicateText(text: string, id = 'adhoc'): AdjudicationResult {
  return adjudicateFragment({
    id,
    batch: 'base',
    ordinal: 0,
    kind: 'mixed',
    title: id,
    text,
  });
}
