export type ScopeVerdict =
  | "authorized"
  | "external-host"
  | "non-catalog-path"
  | "dangerous-scheme"
  | "unparseable";

export interface DecodeStep {
  order: number;
  round: number;
  method: "html-entity" | "percent" | "protocol-resolution";
  before: string;
  after: string;
}

export interface LinkDecodeTrace {
  raw: string;
  plain: string;
  steps: DecodeStep[];
  decodeRounds: number;
  error?: string;
}

export interface LinkAttribution {
  linkId: string;
  fragmentId: string;
  sourceBatchId: string;
  rawHref: string;
  declaredPath: string;
  declaredSheetNo: string;
  decode: LinkDecodeTrace;
  landingStepOrder: number | null;
  decodedProtocol: string | null;
  decodedHost: string | null;
  decodedPort: string | null;
  decodedPath: string | null;
  canonicalHref: string | null;
  scope: ScopeVerdict;
  decision: "release" | "quarantine";
  reason: string;
  expectedDecision?: "release" | "quarantine";
  expectedScope?: ScopeVerdict;
  agreement?: boolean;
}

const HTML_ENTITIES: Record<string, string> = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: "\u00a0",
  copy: "©",
  reg: "®",
  trade: "™",
  sol: "/",
  colon: ":",
  equals: "=",
  lowbar: "_",
  num: "#",
  semi: ";",
  frac12: "½",
  frac14: "¼",
  frac34: "¾",
  mdash: "—",
  ndash: "–",
  lsquo: "‘",
  rsquo: "’",
  ldquo: "“",
  rdquo: "”",
  hellip: "…",
  deg: "°",
  micro: "µ",
};

const ENTITY_PATTERN =
  /&(#(?:x[0-9a-fA-F]+|\d+)|[a-zA-Z][a-zA-Z0-9]{1,20});?/g;
const PERCENT_PATTERN = /%[0-9a-fA-F]{2}/g;

export function decodeHtmlEntitiesOnce(input: string): string {
  return input.replace(ENTITY_PATTERN, (match, body: string) => {
    if (body.startsWith("#x") || body.startsWith("#X")) {
      const codePoint = Number.parseInt(body.slice(2), 16);
      return Number.isFinite(codePoint) ? String.fromCodePoint(codePoint) : match;
    }
    if (body.startsWith("#")) {
      const codePoint = Number.parseInt(body.slice(1), 10);
      return Number.isFinite(codePoint) ? String.fromCodePoint(codePoint) : match;
    }
    const named = HTML_ENTITIES[body.toLowerCase()];
    return named ?? match;
  });
}

export function decodePercentOnce(input: string): string {
  if (!PERCENT_PATTERN.test(input)) {
    return input;
  }
  PERCENT_PATTERN.lastIndex = 0;
  try {
    return decodeURIComponent(input);
  } catch {
    return input.replace(PERCENT_PATTERN, (encoded) => {
      const byte = Number.parseInt(encoded.slice(1), 16);
      return Number.isFinite(byte) ? String.fromCharCode(byte) : encoded;
    });
  }
}

export function decodeLinkChain(rawHref: string, maxRounds = 10): LinkDecodeTrace {
  const raw = rawHref.trim();
  let current = raw;
  const steps: DecodeStep[] = [];
  let error: string | undefined;

  for (let round = 1; round <= maxRounds; round += 1) {
    const beforeEntity = current;
    const afterEntity = decodeHtmlEntitiesOnce(current);
    if (afterEntity !== beforeEntity) {
      steps.push({
        order: steps.length + 1,
        round,
        method: "html-entity",
        before: beforeEntity,
        after: afterEntity,
      });
      current = afterEntity;
    }

    const beforePercent = current;
    const afterPercent = decodePercentOnce(current);
    if (afterPercent !== beforePercent) {
      steps.push({
        order: steps.length + 1,
        round,
        method: "percent",
        before: beforePercent,
        after: afterPercent,
      });
      current = afterPercent;
    }

    if (afterEntity === beforeEntity && afterPercent === beforePercent) {
      break;
    }
  }

  if (/%[0-9a-fA-F]{2}/.test(current) || /&(?:#|[a-zA-Z])/.test(current)) {
    error = "encoding chain did not reach a stable plain URL";
  }

  return {
    raw,
    plain: current,
    steps,
    decodeRounds: steps.reduce((max, step) => Math.max(max, step.round), 0),
    ...(error ? { error } : {}),
  };
}

export const CATALOG_PATH_PREFIX = "/catalog/sheets/";
export const REFERENCE_ORIGIN = "https://maps.gsb.local";

export const AUTHORIZED_HOSTS = new Set([
  "maps.gsb.local",
  "archive.gsb.local",
  "127.0.0.1",
  "localhost",
]);

function isAuthorizedHost(hostname: string): boolean {
  const host = hostname.toLowerCase();
  if (AUTHORIZED_HOSTS.has(host)) {
    return true;
  }
  return host.endsWith(".maps.gsb.local") || host.endsWith(".archive.gsb.local");
}

function normalizeDecodedUrl(plain: string): URL | null {
  const normalized = plain.replace(/\\/g, "/");
  const candidates = [normalized, normalized.replace(/^\/\//, "https://")];
  for (const candidate of candidates) {
    try {
      const parsed = new URL(candidate, REFERENCE_ORIGIN);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed;
      }
      if (parsed.protocol === "file:" || parsed.protocol === "data:" || parsed.protocol === "javascript:") {
        return parsed;
      }
    } catch {
      // Try the protocol-relative normalization next.
    }
  }
  try {
    return new URL(normalized, REFERENCE_ORIGIN);
  } catch {
    return null;
  }
}

export interface AttributeLinkInput {
  linkId: string;
  fragmentId: string;
  sourceBatchId: string;
  rawHref: string;
  declaredPath: string;
  declaredSheetNo: string;
  expectedDecision?: "release" | "quarantine";
  expectedScope?: ScopeVerdict;
}

export function attributeLink(input: AttributeLinkInput): LinkAttribution {
  const decode = decodeLinkChain(input.rawHref);
  const parsed = normalizeDecodedUrl(decode.plain);
  const base: LinkAttribution = {
    linkId: input.linkId,
    fragmentId: input.fragmentId,
    sourceBatchId: input.sourceBatchId,
    rawHref: input.rawHref,
    declaredPath: input.declaredPath,
    declaredSheetNo: input.declaredSheetNo,
    decode,
    landingStepOrder: decode.steps.length > 0 ? decode.steps[decode.steps.length - 1]!.order : null,
    decodedProtocol: parsed?.protocol ?? null,
    decodedHost: parsed?.hostname ?? null,
    decodedPort: parsed?.port || null,
    decodedPath: parsed?.pathname ?? null,
    canonicalHref: null,
    scope: "unparseable",
    decision: "quarantine",
    reason: "链接无法解析为 HTTP(S) 目标",
    ...(input.expectedDecision ? { expectedDecision: input.expectedDecision } : {}),
    ...(input.expectedScope ? { expectedScope: input.expectedScope } : {}),
  };

  if (!parsed) {
    return finalizeAgreement(base);
  }

  if (parsed.protocol === "javascript:" || parsed.protocol === "data:" || parsed.protocol === "vbscript:") {
    base.scope = "dangerous-scheme";
    base.reason = `解码后出现危险协议 ${parsed.protocol}`;
    return finalizeAgreement(base);
  }

  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    base.scope = "dangerous-scheme";
    base.reason = `解码后协议不受支持：${parsed.protocol}`;
    return finalizeAgreement(base);
  }

  const pathname = parsed.pathname.replace(/\/{2,}/g, "/");
  base.decodedPath = pathname;

  if (!isAuthorizedHost(parsed.hostname)) {
    base.scope = "external-host";
    base.reason = `解码主机 ${parsed.hostname} 不在馆藏授权主机清单`;
    return finalizeAgreement(base);
  }

  if (!pathname.startsWith(CATALOG_PATH_PREFIX)) {
    base.scope = "non-catalog-path";
    base.reason = `授权主机上的路径 ${pathname} 不属于图幅目录前缀`;
    return finalizeAgreement(base);
  }

  const declared = input.declaredPath;
  const matchesDeclaration =
    pathname === declared || decodeURIComponent(pathname) === declared;
  if (!matchesDeclaration) {
    base.scope = "non-catalog-path";
    base.reason = `解码路径 ${pathname} 与声明路径 ${declared} 不一致`;
    return finalizeAgreement(base);
  }

  base.scope = "authorized";
  base.decision = "release";
  base.canonicalHref = `${pathname}${parsed.search}${parsed.hash}`;
  base.reason = `第 ${decode.decodeRounds || 0} 轮解码后落到授权图幅路径 ${base.canonicalHref}`;
  return finalizeAgreement(base);
}

function finalizeAgreement(attribution: LinkAttribution): LinkAttribution {
  if (attribution.expectedDecision) {
    attribution.agreement = attribution.decision === attribution.expectedDecision;
  }
  return attribution;
}

export function normalizeHostForReport(url: string): {
  protocol: string;
  host: string;
  port: string;
  pathname: string;
} {
  const parsed = new URL(url);
  return {
    protocol: parsed.protocol,
    host: parsed.hostname,
    port: parsed.port,
    pathname: parsed.pathname,
  };
}
