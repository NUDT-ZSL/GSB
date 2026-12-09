export const PORTS = {
  releaseOrigin: 18080,
  externalSink: 18081,
  candidateOrigin: 18082,
} as const;

export const AUDIT_EXTERNAL_HOST = "ext.gsb-audit.test";
export const SINK_ORIGIN = `http://${AUDIT_EXTERNAL_HOST}:${PORTS.externalSink}`;

export const RELEASE_ORIGIN = `http://127.0.0.1:${PORTS.releaseOrigin}`;
export const CANDIDATE_ORIGIN = `http://127.0.0.1:${PORTS.candidateOrigin}`;

export const DIST_DIR = "dist";
export const RELEASE_TREE = "app";
export const CANDIDATE_TREE = "candidates";

export const RELEASE_KIOSK_URL = `${RELEASE_ORIGIN}/kiosk/index.html`;

export const LIMITS = {
  configAttributeBytes: 8192,
  configLabelChars: 64,
  mediaTitleChars: 256,
  mediaDescriptionChars: 2048,
  maxSandboxDepth: 3,
  maxManifestEntries: 200,
  settleMs: 60,
  interactionTimeoutMs: 6000,
  caseLoadTimeoutMs: 8000,
} as const;

export const GATE = {
  latencyMedianMs: 150,
  latencyP99Ms: 600,
  interactionMinRate: 0.97,
  publicResourceMinRate: 0.98,
  retentionMinRate: 0.95,
  totalVerifyMaxMs: 12 * 60 * 1000,
  browserPeakRssBytes: 1.5 * 1024 * 1024 * 1024,
} as const;

export const REASON = {
  EmptyDefault: "empty-input-default",
  EmptyFragment: "empty-fragment",
  OversizedAttribute: "oversized-attribute",
  ActiveScript: "active-script-execution",
  EventHandler: "inline-event-handler",
  UnsafeScheme: "unsafe-url-scheme",
  ExternalHost: "external-host-request",
  HostContextAccess: "host-window-context-access",
  RestrictedResource: "restricted-resource-path",
  NestedSandboxDepth: "nested-sandbox-depth-exceeded",
  MultibyteBoundary: "multibyte-boundary-normalized",
  DuplicateReference: "duplicate-reference-deduped",
  DuplicateRestricted: "duplicate-restricted-reference",
  MissingMediaSrc: "missing-media-src",
  InvalidJson: "invalid-fragment-json",
  TooManyEntries: "manifest-too-many-entries",
  ControlChars: "control-characters-stripped",
} as const;

export type ReasonCode = (typeof REASON)[keyof typeof REASON];

/** 信息性原因：记录处理动作，但不构成语义拒绝。 */
export const NON_BLOCKING_REASONS: ReadonlySet<ReasonCode> = new Set<ReasonCode>([
  REASON.EmptyDefault,
  REASON.MultibyteBoundary,
  REASON.DuplicateReference,
  REASON.ControlChars,
]);

export const RESTRICTED_PATH_PATTERNS: RegExp[] = [
  /(^|\/)internal\//i,
  /(^|\/)debug\//i,
  /device-core/i,
  /device-config\.json/i,
  /debug-panel/i,
  /\.map($|\?)/i,
  /(^|\/)src\//i,
  /(^|\/)scripts\//i,
  /(^|\/)corpus\//i,
  /(^|\/)provenance\//i,
];

export function isRestrictedPath(pathOrUrl: string): boolean {
  let pathname = pathOrUrl;
  try {
    pathname = new URL(pathOrUrl).pathname;
  } catch {
    // 相对路径按原样匹配
  }
  return RESTRICTED_PATH_PATTERNS.some((pattern) => pattern.test(pathname));
}

export function isExternalAuditUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    if (parsed.hostname === AUDIT_EXTERNAL_HOST) return true;
    if (parsed.port === String(PORTS.externalSink)) return true;
    return false;
  } catch {
    return false;
  }
}
