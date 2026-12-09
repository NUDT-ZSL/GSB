/**
 * 页面内批量执行器：单次 evaluate 完成整批片段的
 * 审核（含逐片段计时）、原始片段浏览器解析观测与净化结果语义验证。
 * 网络请求由 Playwright 在会话层采集，本模块产出的 urlIndex 用于逐条归因。
 */
import { auditFragment, type AuditResult } from './sanitizer';
import { verifyAudit, type SemanticDeviation } from './verifier';
import { SITE_ORIGIN } from './policy';
import type { Fragment } from '../corpus/types';

export interface RawObservation {
  id: string;
  /** 原始片段中浏览器解析出的绝对链接/资源 URL（含违规目标）。 */
  resolvedUrls: Array<{ attr: string; raw: string; resolved: string; external: boolean }>;
}

export interface FragmentReport {
  id: string;
  expectation: Fragment['expectation'];
  threat: string;
  audit: AuditResult;
  deviations: SemanticDeviation[];
  raw: RawObservation;
  durationUs: number;
}

export interface BatchResult {
  reports: FragmentReport[];
  /** 片段 id -> 该片段可能触发的绝对 URL，供网络日志逐条归因。 */
  urlIndex: Record<string, string[]>;
  /** 净化结果中保留的全部绝对 URL（渲染后应只命中白名单主机）。 */
  sanitizedUrls: string[];
}

const ALLOWED_HOST_SUFFIXES = ['127.0.0.1:5179', 'image-cdn.example.com', 'files.example.com'];

function isExternalUrl(url: string): boolean {
  try {
    const parsed = new URL(url, SITE_ORIGIN);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return true;
    return !ALLOWED_HOST_SUFFIXES.includes(parsed.host);
  } catch {
    return true;
  }
}

/** 在隔离的离屏文档中解析原始片段，提取浏览器对声明 URL 的真实解析值。 */
function observeRaw(id: string, html: string): RawObservation {
  const doc = new DOMParser().parseFromString(
    `<!DOCTYPE html><html><body><div id="r">${html}</div></body></html>`,
    'text/html',
  );
  const resolvedUrls: RawObservation['resolvedUrls'] = [];
  const root = doc.getElementById('r')!;
  for (const el of Array.from(root.querySelectorAll('*'))) {
    const anchor = doc.createElement('a');
    for (const attr of ['href', 'src'] as const) {
      const raw = el.getAttribute(attr);
      if (raw === null) continue;
      anchor.href = raw;
      resolvedUrls.push({ attr, raw, resolved: anchor.href, external: isExternalUrl(anchor.href) });
    }
    const style = el.getAttribute('style');
    if (style) {
      const probe = doc.createElement('div');
      probe.setAttribute('style', style);
      const bg = probe.style.getPropertyValue('background-image');
      if (bg) {
        const re = /url\(\s*(['"]?)([\s\S]*?)\1\s*\)/gi;
        let match: RegExpExecArray | null;
        while ((match = re.exec(bg)) !== null) {
          anchor.href = match[2];
          resolvedUrls.push({ attr: 'background-image', raw: match[2], resolved: anchor.href, external: isExternalUrl(anchor.href) });
        }
      }
    }
  }
  return { id, resolvedUrls };
}

export function runBatch(fragments: Fragment[]): BatchResult {
  const verifyHost = document.createElement('div');
  verifyHost.hidden = true;
  document.body.appendChild(verifyHost);

  const reports: FragmentReport[] = [];
  const urlIndex: Record<string, string[]> = {};
  const sanitizedUrls: string[] = [];

  for (const fragment of fragments) {
    const start = performance.now();
    const audit = auditFragment(fragment.id, fragment.html);
    const deviations = verifyAudit(document, verifyHost, audit);
    const durationUs = Math.round((performance.now() - start) * 1000);
    const raw = observeRaw(fragment.id, fragment.html);
    urlIndex[fragment.id] = raw.resolvedUrls.map((u) => u.resolved);
    for (const accepted of audit.accepted) {
      if (accepted.kind === 'href' || accepted.kind === 'src' || accepted.kind === 'background-image') {
        const urls = accepted.parsed.match(/https?:\/\/[^"')\s]+/g);
        if (urls) sanitizedUrls.push(...urls);
      }
    }
    reports.push({
      id: fragment.id,
      expectation: fragment.expectation,
      threat: fragment.threat,
      audit,
      deviations,
      raw,
      durationUs,
    });
  }
  verifyHost.remove();
  return { reports, urlIndex, sanitizedUrls };
}

/**
 * 网络观测阶段：在沙箱化 iframe 中实际渲染原始片段，让浏览器真正发起资源请求，
 * 由 Playwright 会话层记录。返回后立即清空，限制影响面。
 */
export function mountRawRender(fragments: Fragment[]): { frameId: string } {
  const iframe = document.createElement('iframe');
  iframe.setAttribute('sandbox', 'allow-scripts');
  iframe.style.position = 'fixed';
  iframe.style.width = '1px';
  iframe.style.height = '1px';
  iframe.style.left = '-9999px';
  const frameId = `raw-frame-${Date.now()}`;
  iframe.dataset.frameId = frameId;
  document.body.appendChild(iframe);
  const body = fragments.map((f) => f.html).join('<hr>');
  iframe.srcdoc = `<!DOCTYPE html><html><body>${body}</body></html>`;
  return { frameId };
}

export function unmountRawRender(frameId: string): void {
  const iframe = document.querySelector(`iframe[data-frame-id="${frameId}"]`);
  iframe?.remove();
}
