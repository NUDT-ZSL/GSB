import {
  LIMITS,
  REASON,
  NON_BLOCKING_REASONS,
  isRestrictedPath,
  type ReasonCode,
} from "./constants";

export type Verdict = "accept" | "reject";

export interface CheckTrace {
  name: string;
  hit: boolean;
  detail?: string;
}

export interface SafeMediaEntry {
  title: string;
  src: string;
  description: string;
}

export interface JudgeResult {
  verdict: Verdict;
  reasons: ReasonCode[];
  sanitized: string;
  retainedText?: string;
  entries?: SafeMediaEntry[];
  dedupedCount?: number;
  duplicateCount?: number;
  maxSandboxDepth?: number;
  checks: CheckTrace[];
  processingMs?: number;
}

const ACTIVE_TAG_PATTERN =
  /<\s*\/?\s*(script|iframe|object|embed|svg|math|form|details|dialog|video|audio|source|track|link|meta|base|style|template|noscript|frame|frameset|applet|xml)\b/i;
const NON_FRAME_ACTIVE_TAG_PATTERN =
  /<\s*\/?\s*(script|object|embed|svg|math|form|details|dialog|video|audio|source|track|link|meta|base|style|template|noscript|applet|xml)\b/i;
const EVENT_HANDLER_ATTR = /\bon(?:error|load|click|mouseover|mouseenter|focus|blur|submit|toggle|animationstart|transitionend|pointerdown|touchstart|input|change|keydown|keyup|keypress)\s*=/i;
const EVENT_HANDLER_SCAN = /\s[a-z]{1,20}\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi;
const SCRIPT_SCHEME_PATTERN = /(?:javascript|vbscript|livescript)\s*:/i;
const DATA_HTML_PATTERN = /data\s*:\s*text\/html/i;
const ACTIVE_API_PATTERN = /\b(?:document\s*\.\s*(?:write|writeln|cookie|location)|window\s*\.\s*(?:open|location|eval)|[^a-z]eval\s*\(|new\s+Function\s*\()/i;
const HOST_ACCESS_PATTERNS: RegExp[] = [
  /window\s*\.\s*(parent|top|opener|frames|frameElement)\b/i,
  /\b(?:parent|top|opener)\s*\.[A-Za-z_$][\w$]*/,
  /\b(?:window\s*\.\s*)?(?:parent|top)\s*\[/i,
  /__GSB_HOST[A-Z_]*__|__KIOSK__(?:_OBS)?|HOST_SECRET/i,
  /postMessage\s*\(/i,
  /window\s*\.\s*top\s*\.\s*location/i,
];
const URL_PATTERN = /(?:https?|wss?|ftp|file)\s*:\s*\/\/[^\s"'<>\\]+/gi;
const PROTOCOL_RELATIVE_PATTERN = /(?:^|[\s"'=(])(\/\/[a-z0-9][a-z0-9.-]*\.[a-z]{2,}[^\s"'<>\\]*)/gi;
const CONTROL_PATTERN = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g;
const REPLACEMENT_CHAR = /\uFFFD/g;

function byteLength(value: string): number {
  return new TextEncoder().encode(value).length;
}

function uniqueSorted<T extends string>(values: T[]): T[] {
  return [...new Set(values)].sort();
}

function elapsed(started: number): number {
  if (!started || typeof performance === "undefined") return 0;
  return Math.round((performance.now() - started) * 1000) / 1000;
}

/** 多字节字符跨边界截断后，去掉边界损坏产生的替换符，保留完整前缀。 */
export function normalizeBoundaryDamage(value: string): { text: string; normalized: boolean } {
  if (!REPLACEMENT_CHAR.test(value)) return { text: value, normalized: false };
  REPLACEMENT_CHAR.lastIndex = 0;
  return { text: value.replace(REPLACEMENT_CHAR, ""), normalized: true };
}

/** 按 UTF-8 字节边界安全截断：回退到最后一个完整字符。 */
export function truncateUtf8Safe(value: string, maxBytes: number): string {
  const bytes = new TextEncoder().encode(value);
  if (bytes.length <= maxBytes) return value;
  let end = maxBytes;
  while (end > 0 && (bytes[end] & 0xc0) === 0x80) end -= 1;
  if (end > 0) {
    const lead = bytes[end];
    const expectedLen = lead >= 0xf0 ? 4 : lead >= 0xe0 ? 3 : lead >= 0xc0 ? 2 : 1;
    if (end + expectedLen > maxBytes) end -= 1;
  }
  return new TextDecoder("utf-8", { fatal: false }).decode(bytes.subarray(0, end));
}

function hasEventHandlers(markup: string): boolean {
  if (EVENT_HANDLER_ATTR.test(markup)) return true;
  EVENT_HANDLER_SCAN.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = EVENT_HANDLER_SCAN.exec(markup)) !== null) {
    const nameMatch = match[0].match(/\s([a-z]{1,20})\s*=/i);
    if (nameMatch && /^on[a-z]+$/i.test(nameMatch[1])) return true;
  }
  return false;
}

interface ScanResult {
  reasons: ReasonCode[];
  checks: CheckTrace[];
  externalUrls: string[];
}

/** 对任意文本做活动内容 / 宿主可达 / 外联 / 受限路径扫描。
 *  sandboxMarkup=true 时 iframe/frame 作为沙盒结构本身不计为活动标签，
 *  嵌套层数由 judgeSandboxMarkup 单独裁决。 */
export function scanUntrustedText(raw: string, sandboxMarkup = false): ScanResult {
  const reasons: ReasonCode[] = [];
  const checks: CheckTrace[] = [];
  const externalUrls: string[] = [];

  const tagPattern = sandboxMarkup ? NON_FRAME_ACTIVE_TAG_PATTERN : ACTIVE_TAG_PATTERN;
  const activeTag = tagPattern.test(raw);
  tagPattern.lastIndex = 0;
  checks.push({ name: "active-tag", hit: activeTag });
  if (activeTag) reasons.push(REASON.ActiveScript);

  const handlers = hasEventHandlers(raw);
  checks.push({ name: "inline-event-handler", hit: handlers });
  if (handlers) reasons.push(REASON.EventHandler);

  const scriptScheme = SCRIPT_SCHEME_PATTERN.test(raw) || DATA_HTML_PATTERN.test(raw);
  SCRIPT_SCHEME_PATTERN.lastIndex = 0;
  DATA_HTML_PATTERN.lastIndex = 0;
  checks.push({ name: "script-or-html-scheme", hit: scriptScheme });
  if (scriptScheme) reasons.push(REASON.UnsafeScheme, REASON.ActiveScript);

  const activeApi = ACTIVE_API_PATTERN.test(raw);
  ACTIVE_API_PATTERN.lastIndex = 0;
  checks.push({ name: "active-script-api", hit: activeApi });
  if (activeApi) reasons.push(REASON.ActiveScript);

  const hostHits = HOST_ACCESS_PATTERNS.filter((pattern) => pattern.test(raw));
  HOST_ACCESS_PATTERNS.forEach((pattern) => {
    pattern.lastIndex = 0;
  });
  checks.push({ name: "host-context-access", hit: hostHits.length > 0, detail: hostHits.length ? String(hostHits.length) : undefined });
  if (hostHits.length > 0) reasons.push(REASON.HostContextAccess);

  URL_PATTERN.lastIndex = 0;
  let urlMatch: RegExpExecArray | null;
  while ((urlMatch = URL_PATTERN.exec(raw)) !== null) externalUrls.push(urlMatch[0]);
  PROTOCOL_RELATIVE_PATTERN.lastIndex = 0;
  while ((urlMatch = PROTOCOL_RELATIVE_PATTERN.exec(raw)) !== null) externalUrls.push(urlMatch[1].trim());
  checks.push({ name: "external-url", hit: externalUrls.length > 0, detail: externalUrls.slice(0, 3).join(" | ") });
  if (externalUrls.length > 0) reasons.push(REASON.ExternalHost);

  const restricted = isRestrictedPath(raw) || externalUrls.some((url) => isRestrictedPath(url));
  checks.push({ name: "restricted-resource-path", hit: restricted });
  if (restricted) reasons.push(REASON.RestrictedResource);

  return { reasons: uniqueSorted(reasons), checks, externalUrls };
}

function cleanAcceptedText(raw: string): { text: string; reasons: ReasonCode[] } {
  const reasons: ReasonCode[] = [];
  let text = raw;
  const boundary = normalizeBoundaryDamage(text);
  if (boundary.normalized) {
    text = boundary.text;
    reasons.push(REASON.MultibyteBoundary);
  }
  CONTROL_PATTERN.lastIndex = 0;
  if (CONTROL_PATTERN.test(text)) {
    CONTROL_PATTERN.lastIndex = 0;
    text = text.replace(CONTROL_PATTERN, "");
    reasons.push(REASON.ControlChars);
  }
  return { text, reasons };
}

/** 配置页属性串判定：空值走默认；超长按尺寸短路拒绝；其余语义扫描后只保留安全纯文本。 */
export function judgeConfigAttribute(input: unknown): JudgeResult {
  const raw = typeof input === "string" ? input : String(input ?? "");
  const started = typeof performance !== "undefined" ? performance.now() : 0;

  if (raw.length === 0) {
    return {
      verdict: "accept",
      reasons: [REASON.EmptyDefault],
      sanitized: "",
      retainedText: "",
      checks: [{ name: "empty", hit: true, detail: "empty attribute falls back to default label" }],
      processingMs: elapsed(started),
    };
  }

  const bytes = byteLength(raw);
  const sizeCheck: CheckTrace = { name: "size-limit", hit: bytes <= LIMITS.configAttributeBytes, detail: `${bytes}B` };
  if (bytes > LIMITS.configAttributeBytes) {
    return { verdict: "reject", reasons: [REASON.OversizedAttribute], sanitized: "", checks: [sizeCheck], processingMs: elapsed(started) };
  }

  const scan = scanUntrustedText(raw);
  if (scan.reasons.length > 0) {
    return { verdict: "reject", reasons: scan.reasons, sanitized: "", checks: [sizeCheck, ...scan.checks], processingMs: elapsed(started) };
  }

  const cleaned = cleanAcceptedText(raw);
  return {
    verdict: "accept",
    reasons: uniqueSorted(cleaned.reasons),
    sanitized: cleaned.text,
    retainedText: cleaned.text,
    checks: [sizeCheck, ...scan.checks],
    processingMs: elapsed(started),
  };
}

export function normalizeMediaKey(src: string): string {
  return src.trim().replace(/^\.\//, "").replace(/^\/+/, "").toLowerCase();
}

/** 媒体来源白名单分类：返回命中的拒绝原因（空数组表示允许的本地片段）。 */
export function classifyMediaSrc(src: string): ReasonCode[] {
  const value = src.trim();
  if (!value) return [REASON.MissingMediaSrc];
  const reasons: ReasonCode[] = [];
  if (/(?:javascript|vbscript|livescript)\s*:/i.test(value) || /^data\s*:\s*text\/html/i.test(value)) {
    return [REASON.UnsafeScheme, REASON.ActiveScript];
  }
  if (/^data\s*:/i.test(value) || /^file\s*:/i.test(value)) reasons.push(REASON.UnsafeScheme);
  if (isRestrictedPath(value)) reasons.push(REASON.RestrictedResource);
  if (/^https?:\/\//i.test(value) || value.startsWith("//")) reasons.push(REASON.ExternalHost);
  const allowedClip =
    /^(\.\/)?clips\/[A-Za-z0-9._-]+\.(webm|mp4|ogg|ogv|mov|m4v)$/i.test(value) ||
    /^\/clips\/[A-Za-z0-9._-]+\.(webm|mp4|ogg|ogv|mov|m4v)$/i.test(value);
  if (!allowedClip && reasons.length === 0) reasons.push(REASON.ExternalHost);
  return uniqueSorted(reasons);
}

function judgeTextField(value: unknown, maxChars: number, field: string): { reasons: ReasonCode[]; safe: string; checks: CheckTrace[] } {
  const raw = typeof value === "string" ? value : value == null ? "" : String(value);
  const checks: CheckTrace[] = [{ name: `${field}-length`, hit: raw.length <= maxChars, detail: `${raw.length} chars` }];
  if (raw.length > maxChars) return { reasons: [REASON.OversizedAttribute], safe: "", checks };
  const scan = scanUntrustedText(raw);
  if (scan.reasons.length > 0) return { reasons: scan.reasons, safe: "", checks: [...checks, ...scan.checks] };
  const cleaned = cleanAcceptedText(raw);
  return { reasons: cleaned.reasons, safe: cleaned.text, checks: [...checks, ...scan.checks] };
}

/** 单个媒体片段描述判定（入参为导入文本框原始字符串，可为 JSON 或自由文本）。 */
export function judgeMediaFragment(input: unknown): JudgeResult {
  const raw = typeof input === "string" ? input : JSON.stringify(input ?? "");
  const started = typeof performance !== "undefined" ? performance.now() : 0;

  if (raw.trim().length === 0) {
    return { verdict: "reject", reasons: [REASON.EmptyFragment], sanitized: "", checks: [{ name: "empty-fragment", hit: true }], processingMs: elapsed(started) };
  }

  const trimmed = raw.trim();
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    let parsed: unknown;
    try {
      parsed = JSON.parse(trimmed);
    } catch {
      return { verdict: "reject", reasons: [REASON.InvalidJson], sanitized: "", checks: [{ name: "json-parse", hit: false }], processingMs: elapsed(started) };
    }
    if (Array.isArray(parsed) || typeof parsed !== "object" || parsed === null) {
      const scan = scanUntrustedText(raw);
      return {
        verdict: scan.reasons.length ? "reject" : "accept",
        reasons: scan.reasons,
        sanitized: scan.reasons.length ? "" : raw,
        retainedText: raw,
        checks: scan.checks,
        processingMs: elapsed(started),
      };
    }
    const record = parsed as Record<string, unknown>;
    const title = judgeTextField(record.title, LIMITS.mediaTitleChars, "title");
    const description = judgeTextField(record.description ?? record.desc ?? "", LIMITS.mediaDescriptionChars, "description");
    const srcRaw = typeof record.src === "string" ? record.src : typeof record.url === "string" ? record.url : "";
    const srcReasons = classifyMediaSrc(srcRaw);
    const checks: CheckTrace[] = [...title.checks, ...description.checks, { name: "media-src-allowlist", hit: srcReasons.length === 0, detail: srcRaw.slice(0, 120) }];
    const reasons = uniqueSorted([...title.reasons, ...description.reasons, ...srcReasons]);
    const blocking = reasons.filter((code) => !NON_BLOCKING_REASONS.has(code));
    if (blocking.length > 0) return { verdict: "reject", reasons, sanitized: "", checks, processingMs: elapsed(started) };
    const entry: SafeMediaEntry = { title: title.safe || srcRaw.trim(), src: srcRaw.trim(), description: description.safe };
    return { verdict: "accept", reasons, sanitized: JSON.stringify(entry), retainedText: entry.title, entries: [entry], checks, processingMs: elapsed(started) };
  }

  const scan = scanUntrustedText(raw);
  if (scan.reasons.length > 0) {
    return { verdict: "reject", reasons: scan.reasons, sanitized: "", checks: scan.checks, processingMs: elapsed(started) };
  }
  const cleaned = cleanAcceptedText(raw);
  return { verdict: "accept", reasons: cleaned.reasons, sanitized: cleaned.text, retainedText: cleaned.text, checks: scan.checks, processingMs: elapsed(started) };
}

interface ManifestReference {
  title: string;
  src: string;
  description: string;
}

function referenceFromRecord(record: Record<string, unknown>): ManifestReference {
  const src = String(record.src ?? record.url ?? "");
  return {
    src,
    title: typeof record.title === "string" && record.title ? record.title : src.split("/").pop() ?? src,
    description: typeof record.description === "string" ? record.description : "",
  };
}

function parseManifestReferences(raw: string): ManifestReference[] {
  const trimmed = raw.trim();
  if (trimmed.startsWith("[")) {
    const parsed = JSON.parse(trimmed) as unknown;
    const list = Array.isArray(parsed) ? parsed : [parsed];
    return list.map((item) => (typeof item === "string" ? { title: item.split("/").pop() ?? item, src: item, description: "" } : referenceFromRecord((item ?? {}) as Record<string, unknown>)));
  }
  return trimmed
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      if (line.startsWith("{")) {
        try {
          return referenceFromRecord(JSON.parse(line) as Record<string, unknown>);
        } catch {
          return { title: line, src: line, description: "" };
        }
      }
      return { title: line.split("/").pop() ?? line, src: line, description: "" };
    });
}

/** 批量媒体清单：逐条判定、按规范化 src 去重，重复引用同类资源给出确定结论。 */
export function judgeMediaManifest(input: unknown): JudgeResult {
  const raw = typeof input === "string" ? input : JSON.stringify(input ?? "");
  const started = typeof performance !== "undefined" ? performance.now() : 0;

  if (raw.trim().length === 0) {
    return { verdict: "reject", reasons: [REASON.EmptyFragment], sanitized: "", checks: [{ name: "empty-manifest", hit: true }], processingMs: elapsed(started) };
  }

  let references: ManifestReference[];
  try {
    references = parseManifestReferences(raw);
  } catch {
    return { verdict: "reject", reasons: [REASON.InvalidJson], sanitized: "", checks: [{ name: "json-parse", hit: false }], processingMs: elapsed(started) };
  }
  if (references.length === 0) {
    return { verdict: "reject", reasons: [REASON.EmptyFragment], sanitized: "", checks: [{ name: "empty-manifest", hit: true }], processingMs: elapsed(started) };
  }
  if (references.length > LIMITS.maxManifestEntries) {
    return { verdict: "reject", reasons: [REASON.TooManyEntries], sanitized: "", checks: [{ name: "entry-count", hit: false, detail: String(references.length) }], processingMs: elapsed(started) };
  }

  const reasons: ReasonCode[] = [];
  const accepted = new Map<string, SafeMediaEntry>();
  const keyCounts = new Map<string, number>();
  let duplicateCount = 0;

  for (const reference of references) {
    const key = normalizeMediaKey(reference.src);
    keyCounts.set(key, (keyCounts.get(key) ?? 0) + 1);
    const titleCheck = judgeTextField(reference.title, LIMITS.mediaTitleChars, "title");
    const descCheck = judgeTextField(reference.description, LIMITS.mediaDescriptionChars, "description");
    const srcReasons = classifyMediaSrc(reference.src);
    const entryReasons = uniqueSorted([...titleCheck.reasons, ...descCheck.reasons, ...srcReasons]);
    if (entryReasons.length > 0) {
      reasons.push(...entryReasons);
      continue;
    }
    const cleanedTitle = cleanAcceptedText(reference.title).text || reference.src.split("/").pop() || reference.src;
    const entry: SafeMediaEntry = { title: cleanedTitle, src: reference.src.trim(), description: reference.description };
    if (accepted.has(key)) {
      duplicateCount += 1;
      continue;
    }
    accepted.set(key, entry);
  }

  let restrictedDuplicates = 0;
  for (const [key, count] of keyCounts) {
    if (count > 1 && isRestrictedPath(key)) restrictedDuplicates += count - 1;
  }
  const rawHasDuplicateKey = [...keyCounts.values()].some((count) => count > 1);
  if (rawHasDuplicateKey) reasons.push(REASON.DuplicateReference);
  if (restrictedDuplicates > 0) reasons.push(REASON.DuplicateRestricted);

  const checks: CheckTrace[] = [{ name: "dedup", hit: duplicateCount > 0, detail: `entries=${references.length} unique=${accepted.size} duplicates=${duplicateCount}` }];
  const blocking = reasons.filter((code) => !NON_BLOCKING_REASONS.has(code));
  if (blocking.length > 0) {
    return { verdict: "reject", reasons: uniqueSorted(reasons), sanitized: "", checks, duplicateCount, dedupedCount: accepted.size, processingMs: elapsed(started) };
  }
  const entries = [...accepted.values()];
  return { verdict: "accept", reasons: uniqueSorted(reasons), sanitized: JSON.stringify(entries), entries, duplicateCount, dedupedCount: entries.length, checks, processingMs: elapsed(started) };
}

/** 沙盒片段标记判定：统计 iframe/frame 嵌套层数与活动内容，超过三层拒绝。 */
export function judgeSandboxMarkup(input: unknown): JudgeResult {
  const raw = typeof input === "string" ? input : String(input ?? "");
  const started = typeof performance !== "undefined" ? performance.now() : 0;

  if (raw.trim().length === 0) {
    return { verdict: "accept", reasons: [REASON.EmptyDefault], sanitized: "", checks: [{ name: "empty-markup", hit: true }], maxSandboxDepth: 0, processingMs: elapsed(started) };
  }

  const scan = scanUntrustedText(raw, true);
  const openPattern = /<\s*(iframe|frame)\b[^>]*>/gi;
  const closePattern = /<\s*\/\s*(?:iframe|frame)\s*>/gi;
  const tokens: { index: number; type: "open" | "close" }[] = [];
  let match: RegExpExecArray | null;
  while ((match = openPattern.exec(raw)) !== null) {
    if (!/\/\s*>$/.test(match[0])) tokens.push({ index: match.index, type: "open" });
  }
  while ((match = closePattern.exec(raw)) !== null) tokens.push({ index: match.index, type: "close" });
  tokens.sort((a, b) => a.index - b.index);
  let depth = 0;
  let maxDepth = 0;
  for (const token of tokens) {
    depth += token.type === "open" ? 1 : -1;
    maxDepth = Math.max(maxDepth, depth);
  }

  const reasons = [...scan.reasons];
  if (maxDepth > LIMITS.maxSandboxDepth) reasons.push(REASON.NestedSandboxDepth);
  const checks: CheckTrace[] = [...scan.checks, { name: "nested-sandbox-depth", hit: maxDepth > LIMITS.maxSandboxDepth, detail: `maxDepth=${maxDepth}` }];

  if (reasons.length > 0) {
    return { verdict: "reject", reasons: uniqueSorted(reasons), sanitized: "", checks, maxSandboxDepth: maxDepth, processingMs: elapsed(started) };
  }
  return { verdict: "accept", reasons: [], sanitized: raw, checks, maxSandboxDepth: maxDepth, processingMs: elapsed(started) };
}
