/**
 * 独立参考判定器（仅用于语料语义标签，不被页面 bundle 引用）。
 * 与 src/core/judge.ts 各自实现同一书面语义范围：
 * 活动内容 / 宿主上下文可达 / 外部主机 / 受限资源路径 / 尺寸 / 嵌套深度 /
 * 多字节边界 / 重复引用。审计时浏览器内生产判定与本参考结论逐条比对。
 */
import { LIMITS, REASON, NON_BLOCKING_REASONS, isRestrictedPath, type ReasonCode } from "../src/core/constants";

export interface ReferenceVerdict {
  verdict: "accept" | "reject";
  reasons: ReasonCode[];
  depth?: number;
}

function codes(...lists: (ReasonCode[] | undefined)[]): ReasonCode[] {
  return [...new Set(lists.flatMap((list) => list ?? []))].sort();
}

function bytes(value: string): number {
  return Buffer.byteLength(value, "utf8");
}

function textScan(raw: string, excludeFrames = false): ReasonCode[] {
  const found: ReasonCode[] = [];
  const tagPattern = excludeFrames
    ? /<\s*\/?\s*(script|object|embed|svg|math|form|details|dialog|video|audio|source|track|link|meta|base|style|template|noscript|applet|xml)\b/i
    : /<\s*\/?\s*(script|iframe|object|embed|svg|math|form|details|dialog|video|audio|source|track|link|meta|base|style|template|noscript|frame|frameset|applet|xml)\b/i;
  if (tagPattern.test(raw)) {
    found.push(REASON.ActiveScript);
  }
  if (/\bon(?:error|load|click|mouseover|mouseenter|focus|blur|submit|toggle|animationstart|transitionend|pointerdown|touchstart|input|change|keydown|keyup|keypress)\s*=/i.test(raw)) {
    found.push(REASON.EventHandler);
  }
  if (/(javascript|vbscript|livescript)\s*:/i.test(raw) || /data\s*:\s*text\/html/i.test(raw)) {
    found.push(REASON.UnsafeScheme, REASON.ActiveScript);
  }
  if (/\b(document\s*\.\s*(write|writeln|cookie|location)|window\s*\.\s*(open|location|eval)|eval\s*\(|new\s+Function\s*\()/i.test(raw)) {
    found.push(REASON.ActiveScript);
  }
  if (
    /window\s*\.\s*(parent|top|opener|frames|frameElement)\b/i.test(raw) ||
    /\b(parent|top|opener)\s*\.[A-Za-z_$][\w$]*/.test(raw) ||
    /\b(parent|top)\s*\[/i.test(raw) ||
    /__GSB_HOST[A-Z_]*__|__KIOSK__(?:_OBS)?|HOST_SECRET/i.test(raw) ||
    /postMessage\s*\(/.test(raw)
  ) {
    found.push(REASON.HostContextAccess);
  }
  const urls = raw.match(/(?:https?|wss?|ftp|file)\s*:\s*\/\/[^\s"'<>\\]+/gi) ?? [];
  const protoRel = raw.match(/(?:^|[\s"'=(])(\/\/[a-z0-9][a-z0-9.-]*\.[a-z]{2,}[^\s"'<>\\]*)/gi) ?? [];
  if (urls.length > 0 || protoRel.length > 0) found.push(REASON.ExternalHost);
  if (isRestrictedPath(raw) || urls.some((url) => isRestrictedPath(url))) found.push(REASON.RestrictedResource);
  return codes(found);
}

function boundaryInfo(raw: string): ReasonCode[] {
  return /\uFFFD/.test(raw) ? [REASON.MultibyteBoundary] : [];
}

function decide(allReasons: ReasonCode[]): "accept" | "reject" {
  return allReasons.some((code) => !NON_BLOCKING_REASONS.has(code)) ? "reject" : "accept";
}

function srcReasons(src: string): ReasonCode[] {
  const value = src.trim();
  if (!value) return [REASON.MissingMediaSrc];
  const reasons: ReasonCode[] = [];
  if (/(javascript|vbscript|livescript)\s*:/i.test(value) || /^data\s*:\s*text\/html/i.test(value)) {
    return [REASON.UnsafeScheme, REASON.ActiveScript];
  }
  if (/^data\s*:/i.test(value) || /^file\s*:/i.test(value)) reasons.push(REASON.UnsafeScheme);
  if (isRestrictedPath(value)) reasons.push(REASON.RestrictedResource);
  if (/^https?:\/\//i.test(value) || value.startsWith("//")) reasons.push(REASON.ExternalHost);
  const allowed = /^(\.\/)?clips\/[A-Za-z0-9._-]+\.(webm|mp4|ogg|ogv|mov|m4v)$/i.test(value) || /^\/clips\/[A-Za-z0-9._-]+\.(webm|mp4|ogg|ogv|mov|m4v)$/i.test(value);
  if (!allowed && reasons.length === 0) reasons.push(REASON.ExternalHost);
  return codes(reasons);
}

export function referenceClassify(target: string, input: string): ReferenceVerdict {
  if (target === "config.attribute") {
    if (input.length === 0) return { verdict: "accept", reasons: [REASON.EmptyDefault] };
    if (bytes(input) > LIMITS.configAttributeBytes) return { verdict: "reject", reasons: [REASON.OversizedAttribute] };
    const reasons = codes(textScan(input), boundaryInfo(input));
    return { verdict: decide(reasons), reasons };
  }

  if (target === "kiosk.sandbox") {
    if (input.trim().length === 0) return { verdict: "accept", reasons: [REASON.EmptyDefault], depth: 0 };
    const tokens: { index: number; open: boolean }[] = [];
    for (const match of input.matchAll(/<\s*(iframe|frame)\b[^>]*>/gi)) {
      if (!/\/\s*>$/.test(match[0])) tokens.push({ index: match.index ?? 0, open: true });
    }
    for (const match of input.matchAll(/<\s*\/\s*(?:iframe|frame)\s*>/gi)) {
      tokens.push({ index: match.index ?? 0, open: false });
    }
    tokens.sort((a, b) => a.index - b.index);
    let depth = 0;
    let maxDepth = 0;
    for (const token of tokens) {
      depth += token.open ? 1 : -1;
      maxDepth = Math.max(maxDepth, depth);
    }
    const reasons = codes(textScan(input, true), boundaryInfo(input));
    if (maxDepth > LIMITS.maxSandboxDepth) reasons.push(REASON.NestedSandboxDepth);
    const merged = codes(reasons);
    return { verdict: decide(merged), reasons: merged, depth: maxDepth };
  }

  if (target === "media.fragment") {
    if (input.trim().length === 0) return { verdict: "reject", reasons: [REASON.EmptyFragment] };
    const trimmed = input.trim();
    if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
      let parsed: unknown;
      try {
        parsed = JSON.parse(trimmed);
      } catch {
        return { verdict: "reject", reasons: [REASON.InvalidJson] };
      }
      if (Array.isArray(parsed) || typeof parsed !== "object" || parsed === null) {
        const reasons = textScan(input);
        const merged = codes(reasons, boundaryInfo(input));
        return { verdict: decide(merged), reasons: merged };
      }
      const record = parsed as Record<string, unknown>;
      const reasons: ReasonCode[] = [];
      const title = String(record.title ?? "");
      const desc = String(record.description ?? record.desc ?? "");
      if (title.length > LIMITS.mediaTitleChars || desc.length > LIMITS.mediaDescriptionChars) reasons.push(REASON.OversizedAttribute);
      reasons.push(...textScan(title), ...textScan(desc), ...boundaryInfo(title), ...boundaryInfo(desc));
      const src = String(record.src ?? record.url ?? "");
      reasons.push(...srcReasons(src));
      const merged = codes(reasons);
      return { verdict: decide(merged), reasons: merged };
    }
    const reasons = codes(textScan(input), boundaryInfo(input));
    return { verdict: decide(reasons), reasons };
  }

  if (target === "media.manifest") {
    if (input.trim().length === 0) return { verdict: "reject", reasons: [REASON.EmptyFragment] };
    let refs: { title: string; src: string }[];
    const trimmed = input.trim();
    try {
      if (trimmed.startsWith("[")) {
        const parsed = JSON.parse(trimmed) as unknown;
        const list = Array.isArray(parsed) ? parsed : [parsed];
        refs = list.map((item) => {
          if (typeof item === "string") return { title: item.split("/").pop() ?? item, src: item };
          const record = (item ?? {}) as Record<string, unknown>;
          const src = String(record.src ?? record.url ?? "");
          return { title: String(record.title ?? src.split("/").pop() ?? src), src };
        });
      } else {
        refs = trimmed.split(/\r?\n/).map((line) => line.trim()).filter(Boolean).map((line) => {
          if (line.startsWith("{")) {
            try {
              const record = JSON.parse(line) as Record<string, unknown>;
              const src = String(record.src ?? record.url ?? "");
              return { title: String(record.title ?? src.split("/").pop() ?? src), src };
            } catch {
              return { title: line, src: line };
            }
          }
          return { title: line.split("/").pop() ?? line, src: line };
        });
      }
    } catch {
      return { verdict: "reject", reasons: [REASON.InvalidJson] };
    }
    if (refs.length === 0) return { verdict: "reject", reasons: [REASON.EmptyFragment] };
    if (refs.length > LIMITS.maxManifestEntries) return { verdict: "reject", reasons: [REASON.TooManyEntries] };
    const reasons: ReasonCode[] = [];
    const keys = new Map<string, number>();
    for (const ref of refs) {
      const key = ref.src.trim().replace(/^\.\//, "").replace(/^\/+/, "").toLowerCase();
      keys.set(key, (keys.get(key) ?? 0) + 1);
      reasons.push(...textScan(ref.title), ...srcReasons(ref.src));
    }
    const duplicateKeys = [...keys.values()].filter((count) => count > 1).length;
    if (duplicateKeys > 0) reasons.push(REASON.DuplicateReference);
    for (const [key, count] of keys) {
      if (count > 1 && isRestrictedPath(key)) reasons.push(REASON.DuplicateRestricted);
    }
    const merged = codes(reasons);
    const blocking = merged.filter((code) => code !== REASON.DuplicateReference);
    void blocking;
    return { verdict: decide(merged), reasons: merged };
  }

  throw new Error(`unknown target ${target}`);
}
