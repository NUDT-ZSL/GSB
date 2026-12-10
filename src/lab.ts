import contractData from "../data/site-contract.json";
import type { ObjectReading, RawFragmentProbe, SiteContract } from "./types";
import "./styles.css";

declare global {
  interface Window {
    __labReady__?: boolean;
  }
}

const contract = contractData as SiteContract;
const host = document.querySelector<HTMLElement>("#fragmentAuditHost");
if (!host) throw new Error("Missing fragment audit host");

const globals = window as unknown as Record<string, unknown>;
const baseline = new Map<string, unknown>(
  contract.globalNames.map((entry) => [entry.name, globals[entry.name]])
);

function typeOf(value: unknown): string {
  if (value === null) return "null";
  if (value === undefined) return "undefined";
  try {
    return (value as { constructor?: { name?: string } }).constructor?.name
      ?? Object.prototype.toString.call(value).slice(8, -1);
  } catch {
    return "unknown";
  }
}

function signatureOf(value: unknown): string {
  if (value instanceof Element) {
    const href = value instanceof HTMLAnchorElement ? value.href : "";
    const src = value instanceof HTMLImageElement ? value.src : "";
    return [
      value.tagName,
      `role=${value.getAttribute("data-site-object") ?? "none"}`,
      `id=${value.id || "none"}`,
      `name=${value.getAttribute("name") || "none"}`,
      href && `href=${href}`,
      src && `src=${src}`,
      `text=${(value.textContent ?? "").trim().replace(/\s+/g, " ").slice(0, 120)}`
    ].filter(Boolean).join("|");
  }
  if (value instanceof HTMLCollection) {
    return `HTMLCollection:${value.length}:${Array.from(value).map((item) => item.tagName).join(",")}`;
  }
  return String(value).slice(0, 160);
}

function readingFor(name: string, expectedType: string): ObjectReading {
  const candidate = globals[name];
  const element = candidate instanceof Element ? candidate : null;
  const siteObject = element?.getAttribute("data-site-object") ?? null;
  const baselineValue = baseline.get(name);
  let ownership: ObjectReading["ownership"] = "missing";
  if (candidate === baselineValue && siteObject === name) {
    ownership = "site";
  } else if (candidate instanceof HTMLCollection) {
    const containsFragment = Array.from(candidate).some(
      (item) => item.getAttribute("data-site-object") !== name
    );
    ownership = containsFragment ? "fragment" : "site";
  } else if (candidate !== undefined) {
    ownership = "fragment";
  }
  return {
    name,
    expectedType,
    actualType: typeOf(candidate),
    tagName: element?.tagName ?? null,
    siteObject,
    valueSignature: signatureOf(candidate),
    ownership
  };
}

window.__probeRawFragment__ = (html: string): RawFragmentProbe => {
  host.replaceChildren();
  host.innerHTML = html;
  const objectReadings = contract.globalNames.map((entry) => readingFor(entry.name, entry.expectedType));
  const fragmentElementCount = host.querySelectorAll("*").length;
  host.replaceChildren();
  return { objectReadings, fragmentElementCount };
};

window.__resetFragmentProbe__ = () => {
  host.replaceChildren();
};

window.__readLabBaseline__ = () =>
  contract.globalNames.map((entry) => readingFor(entry.name, entry.expectedType));

window.__labReady__ = true;
document.documentElement.dataset.labReady = "true";
