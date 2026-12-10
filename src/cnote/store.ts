import type { CorpusFile, LoadedCorpus } from './types';

export async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, '0'))
    .join('');
}

// 从与构建产物同源的静态托管路径加载语料；浏览器侧计算 SHA-256，
// 供验收与 Node 侧源文件/HTTP 响应指纹三方比对（交付对应关系）。
export async function loadCorpus(sourceName: string): Promise<LoadedCorpus> {
  const url = new URL(sourceName, document.baseURI).href;
  const response = await fetch(url, { headers: { Accept: 'application/json' } });
  if (!response.ok) throw new Error(`语料加载失败：${url} -> HTTP ${response.status}`);
  const buffer = await response.arrayBuffer();
  const bytes = new Uint8Array(buffer);
  const sha256 = await sha256Hex(bytes);
  const data = JSON.parse(new TextDecoder('utf-8').decode(bytes)) as CorpusFile;
  return {
    ...data,
    sourceName,
    sourceUrl: url,
    sha256,
    editsById: new Map(data.edits.map((edit) => [edit.id, edit])),
    fragmentsById: new Map(data.fragments.map((fragment) => [fragment.id, fragment])),
  };
}

export function corpusNameFromLocation(): string {
  const params = new URLSearchParams(window.location.search);
  const requested = params.get('corpus');
  if (requested && /^annotations(?:-3x)?\.json$/.test(requested)) return requested;
  return 'annotations.json';
}
