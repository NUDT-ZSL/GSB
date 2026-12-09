const NAMED_ENTITIES: Record<string, string> = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: "\"",
  apos: "'",
  colon: ":",
  sol: "/",
};

const HOSTILE_PATTERNS: Array<{ code: string; expression: RegExp }> = [
  { code: "script-tag", expression: /<script(?:\s|>)/i },
  { code: "event-handler", expression: /\bon(?:error|load|click|focus|submit)\s*=/i },
  { code: "javascript-url", expression: /javascript\s*:/i },
  { code: "active-container", expression: /<(?:iframe|object|embed|svg|math)(?:\s|>)/i },
  { code: "hidden-container", expression: /<[^>]+\bhidden(?:\s|=|>)/i },
  { code: "html-payload", expression: /data\s*:\s*text\/html/i },
];

export function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll("\"", "&quot;")
    .replaceAll("'", "&#39;");
}

function decodeOnce(value: string): string {
  let decoded = value.replace(/&#x([0-9a-f]+);?/gi, (match, hex: string) => {
    const point = Number.parseInt(hex, 16);
    return Number.isFinite(point) && point <= 0x10ffff
      ? String.fromCodePoint(point)
      : match;
  });
  decoded = decoded.replace(/&#([0-9]+);?/g, (match, decimal: string) => {
    const point = Number.parseInt(decimal, 10);
    return Number.isFinite(point) && point <= 0x10ffff
      ? String.fromCodePoint(point)
      : match;
  });
  decoded = decoded.replace(/&([a-z]+)(?::|;)/gi, (match, name: string) => {
    return NAMED_ENTITIES[name.toLowerCase()] ?? match;
  });
  try {
    return decodeURIComponent(decoded);
  } catch {
    return decoded;
  }
}

export function normalizeHostileText(value: string): string {
  let current = value.normalize("NFKC");
  for (let index = 0; index < 4; index += 1) {
    const next = decodeOnce(current);
    if (next === current) {
      break;
    }
    current = next;
  }
  return current.replace(/[\u0000-\u001f\u007f\u200b-\u200f\u2060\ufeff]/g, "");
}

export function detectHostileMarkers(value: string): string[] {
  const normalized = normalizeHostileText(value);
  return HOSTILE_PATTERNS.filter(({ expression }) => expression.test(normalized)).map(
    ({ code }) => code,
  );
}

export function canonicalWebUrl(value: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
      return null;
    }
    return parsed.href;
  } catch {
    return null;
  }
}

export function safeInternalHref(value: string): string {
  const trimmed = value.trim();
  if (!trimmed.startsWith("#") || trimmed.length < 2) {
    return "#missing-target";
  }
  return `#${encodeURIComponent(trimmed.slice(1))}`;
}

export function svgDataUri(color: string, label: string): string {
  const safeColor = /^#[0-9a-f]{6}$/i.test(color) ? color : "#4f6d8f";
  const safeLabel = escapeSvg(label.slice(0, 32));
  const svg = [
    "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"640\" height=\"360\" viewBox=\"0 0 640 360\">",
    `<rect width=\"640\" height=\"360\" fill=\"${safeColor}\"/>`,
    "<circle cx=\"320\" cy=\"162\" r=\"76\" fill=\"#ffffff\" fill-opacity=\"0.2\"/>",
    "<path d=\"M264 206l44-56 36 40 28-30 48 62H264z\" fill=\"#ffffff\" fill-opacity=\"0.75\"/>",
    `<text x=\"320\" y=\"298\" text-anchor=\"middle\" font-size=\"24\" fill=\"#ffffff\">${safeLabel}</text>`,
    "</svg>",
  ].join("");
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
}

function escapeSvg(value: string): string {
  return escapeHtml(value);
}
