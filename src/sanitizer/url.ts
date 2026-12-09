import { FORBIDDEN_URI_SCHEMES, OUTBOUND_HOST_HINT, SAFE_STYLE_PROPS } from './policy';

export type UrlVerdict =
  | { ok: true; value: string | null }
  | { ok: false; reason: string };

export function checkUrl(raw: string | null): UrlVerdict {
  if (raw === null) return { ok: true, value: null };
  const value = raw.trim();
  if (value === '') return { ok: true, value: null };
  const lowered = value.toLowerCase().replace(/[\x00-\x20]+/g, '');
  if (/%(?:2[0-9a-f]|3[0-9a-f]|6[0-9a-f]|7[0-9a-f])/i.test(value) && value.includes('%')) {
    return { ok: false, reason: 'URL 中存在编码载荷，需解码后重新提交' };
  }
  for (const scheme of FORBIDDEN_URI_SCHEMES) {
    if (lowered.startsWith(scheme)) return { ok: false, reason: `禁用协议 ${scheme}` };
  }
  if (/^[a-z][a-z0-9+.-]*:/.test(lowered) && !lowered.startsWith('mailto:')) {
    return { ok: false, reason: '仅允许站内相对路径、页内锚点与 mailto' };
  }
  if (OUTBOUND_HOST_HINT.test(value) && !value.startsWith('#')) {
    return { ok: false, reason: '禁止外部主机引用' };
  }
  return { ok: true, value };
}

export function sanitizeStyle(raw: string): { css: string; dropped: string[] } {
  const dropped: string[] = [];
  const kept: string[] = [];
  for (const declaration of raw.split(';')) {
    const colon = declaration.indexOf(':');
    if (colon < 0) continue;
    const prop = declaration.slice(0, colon).trim().toLowerCase();
    const val = declaration.slice(colon + 1).trim();
    if (prop === '' || val === '') continue;
    const allowed = (
      /^[a-z-]+$/.test(prop)
      && SAFE_STYLE_PROPS.has(prop)
      && !/url\s*\(|expression|@import|javascript:|vbscript:|behavior\s*:|-moz-binding|["'<>]|\\/i.test(val)
    );
    if (allowed) kept.push(`${prop}: ${val}`);
    else dropped.push(prop || declaration.trim());
  }
  return { css: kept.join('; '), dropped };
}
