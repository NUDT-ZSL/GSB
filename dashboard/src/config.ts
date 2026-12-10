import type { Lang, Weight } from './types.js';

/**
 * 三个跨源来源。首屏仅对这三个“首屏确定会用到”的来源声明 preconnect：
 *  - tiles  承载首屏主要字节（楼层图层瓦片）
 *  - fonts  承载字体分片字节
 *  - status 承载维保状态 JSON
 * 不声明任何首屏不会发起请求的来源，避免空占连接预算。
 */
export const ORIGINS = {
  static: 'http://127.0.0.1:8080',
  tiles: 'http://127.0.0.1:8081',
  fonts: 'http://127.0.0.1:8082',
  status: 'http://127.0.0.1:8083',
} as const;

// 首屏实际需要的字体分片：中文界面常规+粗体。英文分片仅切换语言时按需加载。
export const FIRST_SCREEN_FONTS: Array<{ lang: Lang; weight: Weight }> = [
  { lang: 'zh', weight: 'regular' },
  { lang: 'zh', weight: 'bold' },
];

// 视口外的语种/字重分片：仅在用户切换到英文界面后才发起请求。
export const EN_FONTS: Array<{ lang: Lang; weight: Weight }> = [
  { lang: 'en', weight: 'regular' },
  { lang: 'en', weight: 'bold' },
];

export function fontUrl(lang: Lang, weight: Weight): string {
  return `${ORIGINS.fonts}/fonts/${lang}-${weight}.woff2`;
}

export function tileUrl(tileIndex: number, scale: string): string {
  return `${ORIGINS.tiles}/tiles/tile-${tileIndex}.json?scale=${scale}`;
}

export function manifestUrl(scale: string): string {
  return `${ORIGINS.status}/status/manifest.json?scale=${scale}`;
}

export function statusShardUrl(buildingId: string, shardOrdinal: number, scale: string): string {
  return `${ORIGINS.status}/status/shard/${buildingId}-${shardOrdinal}.json?scale=${scale}`;
}

// 每个楼层条目的行高，用于视口虚拟化计算。
export const ROW_HEIGHT = 64;
