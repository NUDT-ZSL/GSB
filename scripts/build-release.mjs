// 端到端发布构建：资料 -> 面板模块 -> Vite 构建 -> 注入 buildId -> 生成 release-manifest。
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  existsSync,
  readFileSync,
  writeFileSync,
  readdirSync,
  statSync,
  mkdirSync,
  rmSync,
} from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const run = (cmd, args) => execFileSync(cmd, args, { cwd: root, stdio: 'inherit' });

// 1. 本地资料与面板分块入口
run('node', ['scripts/build-materials.mjs']);
run('node', ['scripts/build-panel-modules.mjs']);
run('node', ['scripts/build-font.mjs']);

// 2. 读取资料指纹与 git 头
const fingerprint = JSON.parse(readFileSync(join(root, 'materials', 'config-fingerprint.json'), 'utf8'));
let gitHead = process.env.GIT_HEAD;
if (!gitHead) {
  try {
    gitHead = execFileSync('git', ['rev-parse', 'HEAD'], { cwd: root }).toString().trim();
  } catch {
    gitHead = 'working-tree';
  }
}
const shortHash = fingerprint.configHash.slice(0, 8);
const shortGit = gitHead === 'working-tree' ? 'work' : gitHead.slice(0, 8);
const buildId = `${fingerprint.catalogVersion}-${shortHash}-${shortGit}`;

// 3. Vite 构建（通过环境变量把 buildId 传给 define）
process.env.BUILD_ID = buildId;
process.env.GIT_HEAD = gitHead;
if (existsSync(join(root, 'dist'))) rmSync(join(root, 'dist'), { recursive: true, force: true });
run('npx', ['vite', 'build']);

// 4. 注入构建标识到产物（index.html 与 JS 中的占位符）
const dist = join(root, 'dist');
const walk = (dir) => {
  const entries = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) entries.push(...walk(full));
    else entries.push(full);
  }
  return entries;
};

const placeholders = {
  '__BUILD_ID_PLACEHOLDER__': buildId,
  '__GIT_HEAD_PLACEHOLDER__': gitHead,
};

for (const file of walk(dist)) {
  if (/\.(js|html|css)$/.test(file)) {
    let content = readFileSync(file, 'utf8');
    for (const [placeholder, value] of Object.entries(placeholders)) {
      content = content.split(placeholder).join(value);
    }
    writeFileSync(file, content);
  }
}

// 5. 生成 release-manifest（逐文件 SHA-256、首屏字节、面板分块归属）
const sha256 = (buffer) => createHash('sha256').update(buffer).digest('hex');
const files = [];
for (const file of walk(dist)) {
  const buffer = readFileSync(file);
  files.push({
    path: relative(dist, file).split('\\').join('/'),
    size: buffer.length,
    sha256: sha256(buffer),
  });
}
files.sort((a, b) => a.path.localeCompare(b.path));

const manifest = JSON.parse(readFileSync(join(dist, '.vite', 'manifest.json'), 'utf8'));
const entry = manifest['index.html'];
const cssEntry = manifest['style.css'];
const panelChunks = files
  .filter((file) => /assets\/(scope|spectrum|thermal|stage)-\d-.*\.js$/.test(file.path))
  .map((file) => ({ path: file.path, size: file.size, sha256: file.sha256 }));

const byBasename = (assetPath) => files.find((file) => file.path === assetPath);
const appJs = byBasename(entry.file);
const cssFile = cssEntry ? byBasename(cssEntry.file) : undefined;
const workerFile = files.find((file) => /assets\/worker-.*\.js$/.test(file.path));
const initialPanelSource = manifest['src/panels/scope-1.ts'];
const initialPanelChunk = initialPanelSource
  ? panelChunks.find((chunk) => chunk.path === initialPanelSource.file)
  : panelChunks[0];
const renderChunk = files.find((file) => /assets\/render-panel-.*\.js$/.test(file.path));

const scriptAndStyleBytes =
  (appJs?.size ?? 0) +
  (workerFile?.size ?? 0) +
  (cssFile?.size ?? 0) +
  (initialPanelChunk?.size ?? 0) +
  (renderChunk?.size ?? 0);

const releaseManifest = {
  schemaVersion: 1,
  buildId,
  build: {
    buildId,
    gitHead,
    configHash: fingerprint.configHash,
    catalogVersion: fingerprint.catalogVersion,
    deviceConfigVersion: fingerprint.deviceConfigVersion,
    dataVersion: fingerprint.dataVersion,
    baselinePanelCount: fingerprint.baselinePanelCount,
    scale3PanelCount: fingerprint.scale3PanelCount,
  },
  servedBy: 'scripts/serve-dist.mjs',
  entry: {
    html: 'index.html',
    appJs: appJs?.path,
    workerJs: workerFile?.path,
    css: cssFile?.path,
  },
  firstScreen: {
    appJsBytes: appJs?.size ?? 0,
    workerJsBytes: workerFile?.size ?? 0,
    cssBytes: cssFile?.size ?? 0,
    initialPanelId: 'scope-1',
    initialPanelChunkPath: initialPanelChunk?.path,
    initialPanelChunkBytes: initialPanelChunk?.size ?? 0,
    sharedRenderChunkPath: renderChunk?.path,
    sharedRenderChunkBytes: renderChunk?.size ?? 0,
    scriptAndStyleBytes,
  },
  panelChunks,
  files,
};

mkdirSync(join(dist), { recursive: true });
writeFileSync(join(dist, 'release-manifest.json'), `${JSON.stringify(releaseManifest, null, 2)}\n`);
console.log(`release built: ${buildId}; first-screen JS+CSS = ${scriptAndStyleBytes} B`);
