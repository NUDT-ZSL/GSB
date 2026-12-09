// 映射引用线索目录与扫描器：
// 线索定义为“可从构建产物文件或本地静态服务实际响应中取得、
// 并能反推内部模块划分或资料出处的映射引用”，分三类：
//  - sourcemap：source map 文件 / sourceMappingURL / map 内容与响应头
//  - module-path：源码路径、打包器/框架标记、分块语义名等模块划分线索
//  - provenance：工作区/任务/仓库标识、生成器与资料来源路径等出处线索
import { readFile, readdir, stat } from 'node:fs/promises';
import { join, relative, sep } from 'node:path';

export const TEXT_EXTENSIONS = new Set([
  '.html', '.htm', '.js', '.mjs', '.cjs', '.css', '.json', '.svg', '.txt', '.xml', '.map',
]);

export const CLUE_RULES = [
  { id: 'SM-URL', kind: 'sourcemap', label: 'sourceMappingURL 引用', pattern: /sourceMappingURL\s*=/i },
  { id: 'SM-MAPKEY', kind: 'sourcemap', label: 'source map 映射字段', pattern: /"sourcesContent"\s*:|"sources"\s*:/ },
  { id: 'SM-KEYWORD', kind: 'sourcemap', label: 'sourcemap 调试关键字', pattern: /sourcemap|source-map/i },
  { id: 'MP-WEBPACK', kind: 'module-path', label: 'webpack 模块映射标记', pattern: /webpack:\/\/|__webpack_require__|webpackChunk/ },
  { id: 'MP-VITE-DEPS', kind: 'module-path', label: 'Vite 动态依赖映射表', pattern: /__vite__mapDeps|__vite__/ },
  { id: 'MP-BUNDLER', kind: 'module-path', label: '打包器/编译器身份标记', pattern: /\b(?:vite|rollup|esbuild|webpack|turbopack|rspack|parcel)\b/i },
  { id: 'MP-SOURCE-PATH', kind: 'module-path', label: '源码文件路径引用', pattern: /[A-Za-z0-9_./-]+\/src\/[A-Za-z0-9_./-]+\.(?:ts|tsx|js|mjs|jsx|vue|svelte)/ },
  { id: 'MP-TS-REF', kind: 'module-path', label: 'TypeScript 源文件引用', pattern: /[\w./-]+\.tsx?\b/ },
  { id: 'MP-NODE-MODULES', kind: 'module-path', label: 'node_modules 路径', pattern: /node_modules\// },
  { id: 'MP-FILE-URI', kind: 'module-path', label: 'file URI 或绝对文件路径', pattern: /file:\/\/\/|\/home\/[\w.-]+\/|\/mnt\/[a-z]\// },
  { id: 'MP-FRAMEWORK', kind: 'module-path', label: '框架运行时标记', pattern: /react-dom|vue\.runtime|__svelte|data-v-[0-9a-f]{6}|__REACT_DEVTOOLS/ },
  { id: 'MP-CHUNK-MAP', kind: 'module-path', label: '手工分块/映射配置痕迹', pattern: /manualChunks|chunkFileNames|sourceMapPathOverrides/ },
  { id: 'PV-TASK-ID', kind: 'provenance', label: '任务工作区标识', pattern: /uid42a8691e|reczz28jVGdRJ7Gy|1122Feedback|codex-relay/i },
  { id: 'PV-REPO', kind: 'provenance', label: '上游仓库标识', pattern: /NUDT-ZSL|\/GSB\b|github\.com\/NUDT/ },
  { id: 'PV-FEEDBACK-PATH', kind: 'provenance', label: 'feedback 任务目录路径', pattern: /feedback[\\/]uid\d+|feedback[\\/]uid42a/ },
  { id: 'PV-WORKSPACE-ARTIFACT', kind: 'provenance', label: '工作区工件元数据引用', pattern: /workspace\.json|artifacts[\\/]workspace/ },
  { id: 'PV-GENERATOR', kind: 'provenance', label: '生成器/出处自陈', pattern: /generated\s+by\s+(?:gen|script)|@generated|DO\s+NOT\s+EDIT|provenance/i },
];

export const HEADER_CLUE_RULES = [
  { id: 'H-SOURCEMAP', kind: 'sourcemap', label: '响应头暴露 SourceMap', header: 'sourcemap' },
  { id: 'H-X-SOURCEMAP', kind: 'sourcemap', label: '响应头暴露 X-SourceMap', header: 'x-sourcemap' },
];

export async function walkFiles(root) {
  const out = [];
  async function walk(dir) {
    const entries = await readdir(dir, { withFileTypes: true });
    for (const entry of entries) {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) await walk(full);
      else if (entry.isFile()) out.push(full);
    }
  }
  await walk(root);
  return out;
}

export function snippetAround(text, match, radius = 60) {
  const start = Math.max(0, match.index - radius);
  const end = Math.min(text.length, match.index + match[0].length + radius);
  return text.slice(start, end).replace(/\s+/g, ' ').slice(0, 180);
}

export function scanTextContent(target, text) {
  const findings = [];
  for (const rule of CLUE_RULES) {
    const regex = new RegExp(rule.pattern.source, rule.pattern.flags.includes('g') ? rule.pattern.flags : `${rule.pattern.flags}g`);
    let match;
    let count = 0;
    while ((match = regex.exec(text)) !== null) {
      count += 1;
      findings.push({
        id: `${rule.id}-${count}`,
        ruleId: rule.id,
        kind: rule.kind,
        label: rule.label,
        target,
        matched: match[0].slice(0, 80),
        snippet: snippetAround(text, match),
      });
      if (count >= 20) break;
      if (match.index === regex.lastIndex) regex.lastIndex += 1;
    }
  }
  return findings;
}

// 扫描构建产物目录：文本文件做内容规则扫描，任何 .map 文件直接计为 sourcemap 线索。
export async function scanDistDirectory(distRoot) {
  const files = await walkFiles(distRoot);
  const findings = [];
  const scanned = [];
  for (const file of files) {
    const rel = relative(distRoot, file).split(sep).join('/');
    const ext = rel.slice(rel.lastIndexOf('.')).toLowerCase();
    if (ext === '.map' || rel.endsWith('.map')) {
      findings.push({
        id: 'SM-FILE-1', ruleId: 'SM-FILE', kind: 'sourcemap',
        label: '产物中存在 source map 文件', target: `dist/${rel}`, matched: rel, snippet: '*.map emitted',
      });
      continue;
    }
    if (TEXT_EXTENSIONS.has(ext)) {
      const text = await readFile(file, 'utf8');
      scanned.push({ target: `dist/${rel}`, bytes: Buffer.byteLength(text, 'utf8') });
      findings.push(...scanTextContent(`dist/${rel}`, text));
    } else {
      const info = await stat(file);
      scanned.push({ target: `dist/${rel}`, bytes: info.size, binary: true });
    }
  }
  return { findings, scanned, fileCount: files.length };
}

// 扫描本地静态服务的实际 HTTP 响应（状态、响应头与解压后正文）。
export async function scanHttpResponses(baseUrl, urls) {
  const findings = [];
  const responses = [];
  for (const urlPath of urls) {
    const url = new URL(urlPath, baseUrl);
    const response = await fetch(url, { headers: { 'Accept-Encoding': 'identity' } });
    const headers = {};
    response.headers.forEach((value, key) => { headers[key.toLowerCase()] = value; });
    responses.push({ url: `${url.origin}${url.pathname}`, status: response.status, headers });
    for (const rule of HEADER_CLUE_RULES) {
      if (headers[rule.header] !== undefined) {
        findings.push({
          id: `H-${rule.id}-1`, ruleId: rule.id, kind: rule.kind, label: rule.label,
          target: `${url.pathname}`, matched: headers[rule.header], snippet: `${rule.header}: ${headers[rule.header]}`,
        });
      }
    }
    const contentType = headers['content-type'] ?? '';
    if (contentType.includes('text') || contentType.includes('json') || contentType.includes('javascript') || contentType.includes('svg')) {
      const body = await response.text();
      findings.push(...scanTextContent(`${url.pathname} (HTTP ${response.status})`, body));
    }
  }
  return { findings, responses };
}

export function distUrlList(distFiles) {
  const urls = new Set(['/']);
  for (const item of distFiles) {
    const target = item.target.replace(/^dist\//, '');
    if (target === 'index.html') urls.add('/index.html');
    else urls.add(`/${target}`);
  }
  return [...urls];
}
