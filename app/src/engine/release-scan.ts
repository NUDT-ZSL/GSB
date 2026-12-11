import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { ALL_INTERNAL_NAMES, INTERNAL_NAMES } from '../corpus/internal-names';

/**
 * 对外托管产物扫描：按内部名称清单逐条核对“可取得条目数”。
 * 扫描覆盖产物内全部文本类文件（html/css/js/json/map/svg），
 * 命中即记录所属文件与匹配范围（要求 3、要求 8）。
 */

export interface InternalNameHit {
  name: string;
  kind: 'design-token' | 'debug-flag';
  file: string;
  /** 命中处前后的片段，便于向信息安全负责人逐条说明范围。 */
  scope: string;
  line: number;
  column: number;
}

export interface ReleaseScanResult {
  scannedAt: string;
  scannedFiles: string[];
  namesChecked: number;
  hitCount: number;
  hits: InternalNameHit[];
  /** 合法排版声明确实保留的证据（防止以整体剥除合法声明换取条目收敛）。 */
  legalDeclarationsRetained: Array<{ file: string; sample: string }>;
}

const TEXT_EXTENSIONS = new Set([
  '.html',
  '.css',
  '.js',
  '.mjs',
  '.json',
  '.map',
  '.svg',
  '.txt',
]);

function listTextFiles(rootDir: string): string[] {
  const files: string[] = [];
  const walk = (dir: string): void => {
    for (const entry of readdirSync(dir)) {
      const fullPath = join(dir, entry);
      const stat = statSync(fullPath);
      if (stat.isDirectory()) {
        walk(fullPath);
      } else if (TEXT_EXTENSIONS.has(fullPath.slice(fullPath.lastIndexOf('.')))) {
        files.push(fullPath);
      }
    }
  };
  walk(rootDir);
  return files.sort();
}

function kindOf(name: string): InternalNameHit['kind'] {
  return INTERNAL_NAMES.designTokens.includes(name) ? 'design-token' : 'debug-flag';
}

export function scanReleaseArtifacts(rootDir: string): ReleaseScanResult {
  const files = listTextFiles(rootDir);
  const hits: InternalNameHit[] = [];
  const legalDeclarationsRetained: ReleaseScanResult['legalDeclarationsRetained'] = [];

  for (const file of files) {
    const content = readFileSync(file, 'utf8');
    const relativeFile = relative(rootDir, file);

    for (const name of ALL_INTERNAL_NAMES) {
      let cursor = 0;
      while (cursor < content.length) {
        const index = content.indexOf(name, cursor);
        if (index === -1) {
          break;
        }
        const before = content.slice(0, index);
        const line = before.split('\n').length;
        const column = index - before.lastIndexOf('\n');
        const scopeStart = Math.max(0, index - 24);
        const scopeEnd = Math.min(content.length, index + name.length + 24);
        hits.push({
          name,
          kind: kindOf(name),
          file: relativeFile,
          scope: content.slice(scopeStart, scopeEnd).replace(/\s+/g, ' ').trim(),
          line,
          column,
        });
        cursor = index + name.length;
      }
    }

    // 合法排版属性仍存在于产物中（font-size/line-height/color/padding-left）。
    if (file.endsWith('.css') && /(font-size|line-height|padding-left)\s*:/.test(content)) {
      const match = content.match(/[^{}]*\{[^{}]*(font-size|line-height|padding-left)[^{}]*\}/);
      legalDeclarationsRetained.push({
        file: relativeFile,
        sample: (match?.[0] ?? content.slice(0, 80)).replace(/\s+/g, ' ').trim(),
      });
    }
  }

  return {
    scannedAt: new Date().toISOString(),
    scannedFiles: files.map((file) => relative(rootDir, file)),
    namesChecked: ALL_INTERNAL_NAMES.length,
    hitCount: hits.length,
    hits,
    legalDeclarationsRetained,
  };
}
