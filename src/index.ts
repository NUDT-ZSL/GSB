export { adjudicateFragment, adjudicateBatch, materializeFragment, percentile, measurePerFragmentLatency } from './core/admission.js';
export { parseStrictFragment, createIssue, makePosition, collectVisibleText, buildBoundarySignature } from './core/parser.js';
export { CONTEXT_SCOPES, CONTEXT_ORDER, ALLOWED_TAGS, ALLOWED_ATTRIBUTES, ALLOWED_CLASS_TOKENS } from './core/contract.js';
export { buildPlacementAudit, countPlacementChanges } from './core/placement.js';
export { expandCorpusForScale } from './core/scale.js';
export { renderSafeNode, renderFragmentTree } from './ui/safe-render.js';
export type {
  AdmissionResult,
  BatchAdmissionReport,
  FragmentRecord,
  CatalogEntry,
  AdmissionIssue,
  IssueCategory,
  IssueCode,
  Decision,
  ContextId,
  ContextScope,
  SafeNode,
  SafeElementNode,
  SafeTextNode,
  PlacementAudit,
  SourcePosition,
  MaterializedFragment,
} from './core/types.js';
