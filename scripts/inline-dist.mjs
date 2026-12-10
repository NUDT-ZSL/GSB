import { createHash } from 'node:crypto';
import { readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

function sha256Base64(content) {
  return createHash('sha256').update(content, 'utf8').digest('base64');
}

export function inlineBuildArtifacts(distRoot) {
  const indexPath = join(distRoot, 'index.html');
  let html = readFileSync(indexPath, 'utf8');
  const inlinedAssets = [];
  let scriptHash = null;
  let styleHash = null;

  html = html.replace(/<link\b[^>]*\brel=["']stylesheet["'][^>]*>/gi, (tag) => {
    const hrefMatch = /\bhref=["']([^"']+)["']/i.exec(tag);
    if (!hrefMatch) return tag;
    const assetPath = join(distRoot, hrefMatch[1].replace(/^\//, ''));
    const content = readFileSync(assetPath, 'utf8');
    const styleText = `\n${content}\n`;
    styleHash = sha256Base64(styleText);
    inlinedAssets.push({ kind: 'style', url: hrefMatch[1], bytes: Buffer.byteLength(content), hash: styleHash });
    return `<style data-build-convergence="css">${styleText}</style>`;
  });

  html = html.replace(
    /<script\b[^>]*\btype=["']module["'][^>]*\bsrc=["']([^"']+)["'][^>]*>\s*<\/script>/gi,
    (tag, src) => {
      const assetPath = join(distRoot, src.replace(/^\//, ''));
      let content = readFileSync(assetPath, 'utf8');
      content = content.replace(/<\/script/gi, '<\\/script');
      const scriptText = `\n${content}\n`;
      scriptHash = sha256Base64(scriptText);
      inlinedAssets.push({ kind: 'script', url: src, bytes: Buffer.byteLength(content), hash: scriptHash });
      return `<script type="module" data-build-convergence="js">${scriptText}</script>`;
    },
  );

  const csp = [
    "default-src 'none'",
    scriptHash ? `script-src 'sha256-${scriptHash}'` : "script-src 'self'",
    styleHash ? `style-src 'sha256-${styleHash}'` : "style-src 'self'",
    "img-src 'self' data:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "base-uri 'none'",
    "form-action 'none'",
    "object-src 'none'",
    "frame-ancestors 'none'",
  ].join('; ');

  writeFileSync(indexPath, html, 'utf8');
  writeFileSync(join(distRoot, 'csp.json'), `${JSON.stringify({ csp, hashes: { script: scriptHash, style: styleHash }, inlinedAssets }, null, 2)}\n`, 'utf8');
  rmSync(join(distRoot, 'assets'), { recursive: true, force: true });

  return { indexPath, csp, inlinedAssets };
}
