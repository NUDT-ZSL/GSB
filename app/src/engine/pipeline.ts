import { buildBaselineFragments } from '../corpus/baseline';
import { buildScale3xFragments } from '../corpus/scale3x';
import { ALL_INTERNAL_NAMES } from '../corpus/internal-names';
import { attributeFragments } from './attribution';
import { configureInternalNames } from './internal-policy';
import { generateStylesheet, type GeneratedStylesheet } from './css-gen';
import { normalizeFragments, type NormalizeResult } from './normalize';
import { walkNodes } from './traverse';
import { detectCrossViewFlips, verifyAgainstReference, type VerifyResult } from './verify';
import type {
  AttributionReport,
  Fragment,
  ReferenceManifest,
} from './types';

export type CorpusMode = 'baseline' | 'scale3x';

export interface PipelineOutput {
  mode: CorpusMode;
  corpusId: string;
  fragments: Fragment[];
  normalized: NormalizeResult;
  report: AttributionReport;
  stylesheet: GeneratedStylesheet;
  verify: VerifyResult;
  flips: { flipElements: number };
  insertionOrder?: string[];
}

export function loadCorpus(mode: CorpusMode): {
  fragments: Fragment[];
  insertionOrder?: string[];
} {
  if (mode === 'baseline') {
    return { fragments: buildBaselineFragments() };
  }
  const generated = buildScale3xFragments(3);
  const byId = new Map(generated.fragments.map((fragment) => [fragment.fragmentId, fragment]));
  const shuffled = generated.insertionOrder
    .map((id) => byId.get(id))
    .filter((fragment): fragment is Fragment => fragment !== undefined);
  return { fragments: shuffled, insertionOrder: generated.insertionOrder };
}

export function runPipeline(mode: CorpusMode, reference: ReferenceManifest): PipelineOutput {
  configureInternalNames(ALL_INTERNAL_NAMES);
  const corpusId = mode === 'baseline' ? 'corpus-baseline-2026-12-11' : 'corpus-scale3x-2026-12-11';
  const loaded = loadCorpus(mode);
  const normalized = normalizeFragments(loaded.fragments);
  const { report, byView } = attributeFragments(normalized.fragments, corpusId);
  const verify = verifyAgainstReference(byView, reference);
  const flips = detectCrossViewFlips(byView);
  const stylesheet = generateStylesheet(normalized.fragments, byView);

  let textNodeCount = 0;
  walkNodes(normalized.fragments, (node) => {
    if (node.tag === '#text') {
      textNodeCount += 1;
    }
  });

  return {
    mode,
    corpusId,
    fragments: normalized.fragments,
    normalized,
    report: {
      ...report,
      stats: {
        ...report.stats,
        mismatchedElements: verify.mismatchedElements,
        crossViewFlipElements: flips.flipElements,
        textNodeCount,
      },
    },
    stylesheet,
    verify,
    flips,
    insertionOrder: loaded.insertionOrder,
  };
}
