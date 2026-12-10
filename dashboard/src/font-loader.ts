import { FIRST_SCREEN_FONTS, EN_FONTS, fontUrl } from './config.js';
import { setPhase } from './data-client.js';
import type { Lang, Weight } from './types.js';

/**
 * 字体按需加载：
 *  - 首屏只加载中文常规/粗体两个分片，英文分片与首屏无关、不发起请求；
 *  - 使用 FontFace API 显式加载，避免浏览器猜测加载多余字重；
 *  - 同一分片只加载一次。
 */
const loaded = new Set<string>();
const faces = new Map<string, FontFace>();

function familyName(lang: Lang, weight: Weight): string {
  return `elev-${lang}-${weight}`;
}

async function loadOne(lang: Lang, weight: Weight): Promise<FontFace> {
  const key = `${lang}-${weight}`;
  const existing = faces.get(key);
  if (existing) return existing;
  const face = new FontFace(
    familyName(lang, weight),
    `url(${fontUrl(lang, weight)}) format('woff2')`,
    { weight: weight === 'bold' ? '700' : '400', style: 'normal' },
  );
  await face.load();
  document.fonts.add(face);
  loaded.add(key);
  faces.set(key, face);
  return face;
}

export async function loadFirstScreenFonts(): Promise<void> {
  setPhase('first-screen-fonts');
  await Promise.all(FIRST_SCREEN_FONTS.map(({ lang, weight }) => loadOne(lang, weight)));
}

export async function loadEnglishFonts(): Promise<void> {
  setPhase('lang-switch');
  await Promise.all(EN_FONTS.map(({ lang, weight }) => loadOne(lang, weight)));
}

export function fontStack(lang: Lang, bold = false): string {
  const weight: Weight = bold ? 'bold' : 'regular';
  return `'${familyName(lang, weight)}', system-ui, sans-serif`;
}

export function isFontLoaded(lang: Lang, weight: Weight): boolean {
  return loaded.has(`${lang}-${weight}`);
}
