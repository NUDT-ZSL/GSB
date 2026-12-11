import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import { scanReleaseArtifacts } from './dist-helpers/release-scan.mjs';
import { execSync } from 'node:child_process';

/**
 * 要求 8：生成对外发布对应说明与内部声明核对结论。
 * 输出 release-audit/release-manifest.<mode>.json 与同名 .md，
 * 列出产物-工程-语料对应关系，以及按名称清单核对后仍可取得条目（应为零）。
 */

const mode = process.argv[2] ?? 'baseline';
const rootDir = join(process.cwd(), 'dist');
const auditDir = join(process.cwd(), 'release-audit');
mkdirSync(auditDir, { recursive: true });

if (!existsSync(rootDir)) {
  console.error('dist 不存在，请先执行 npm run build:' + mode);
  process.exit(1);
}

const scan = scanReleaseArtifacts(rootDir);
const pipelineMeta = JSON.parse(
  readFileSync(join(rootDir, 'pipeline-meta.json'), 'utf8'),
);

const gitSha = process.env.GIT_SHA ?? readGitSha();

const manifest = {
  releasedAt: new Date().toISOString(),
  mode,
  artifact: {
    rootDir,
    files: scan.scannedFiles,
  },
  project: {
    name: 'workbook-style-attribution',
    gitSha,
    sourceTree: 'app/',
  },
  corpus: {
    corpusId: pipelineMeta.corpusId,
    fragmentCount: pipelineMeta.fragmentCount,
    elementCount: pipelineMeta.elementCount,
    textNodeCount: pipelineMeta.textNodeCount,
    emptyFragmentCount: pipelineMeta.emptyFragmentCount,
    insertionOrder: pipelineMeta.insertionOrder,
  },
  gates: {
    mismatchedElements: pipelineMeta.mismatchedElements,
    crossViewFlipElements: pipelineMeta.crossViewFlipElements,
    internalNameNamesChecked: scan.namesChecked,
    internalNameHitsRetrievable: scan.hitCount,
  },
  // 按名称清单核对后“仍可取得”的条目所属文件与范围（放行时必须为空数组）。
  retrievableInternalDeclarations: scan.hits,
  legalDeclarationsRetained: scan.legalDeclarationsRetained,
  releaseDecision: scan.hitCount === 0
    && pipelineMeta.mismatchedElements === 0
    && pipelineMeta.crossViewFlipElements === 0
    ? 'PASS: 可对外发布'
    : 'BLOCK: 存在未闭合门禁，不得对外发布',
};

writeFileSync(
  join(auditDir, `release-manifest.${mode}.json`),
  JSON.stringify(manifest, null, 2),
);

const markdown = renderMarkdown(manifest);
writeFileSync(join(auditDir, `release-manifest.${mode}.md`), markdown);

console.log(`release manifest written: release-audit/release-manifest.${mode}.json`);
console.log(`decision: ${manifest.releaseDecision}`);
console.log(`internal name hits: ${scan.hitCount}/${scan.namesChecked} names checked`);

function readGitSha() {
  try {
    return execSync('git rev-parse HEAD', { encoding: 'utf8' }).trim();
  } catch {
    return 'unknown';
  }
}

function renderMarkdown(data) {
  const lines = [
    `# 对外发布说明（${data.mode}）`,
    '',
    `## 产物-工程-语料对应`,
    `- 产物目录：\`${data.artifact.rootDir}\``,
    `- 工程：${data.project.name}（git: ${data.project.gitSha}，源码：\`${data.project.sourceTree}\`）`,
    `- 语料：${data.corpus.corpusId}，片段 ${data.corpus.fragmentCount}，元素 ${data.corpus.elementCount}，文本节点 ${data.corpus.textNodeCount}，空片段 ${data.corpus.emptyFragmentCount}`,
    '',
    `## 门禁结论`,
    `- 来源不一致元素数：${data.gates.mismatchedElements}`,
    `- 跨视图翻转元素数：${data.gates.crossViewFlipElements}`,
    `- 内部名称核对：可取得 ${data.gates.internalNameHitsRetrievable} / 已核对 ${data.gates.internalNameNamesChecked}`,
    `- 放行结论：${data.releaseDecision}`,
    '',
    `## 按名称清单核对后仍可取得的内部声明条目（文件与范围）`,
  ];
  if (data.retrievableInternalDeclarations.length === 0) {
    lines.push('- 无（零可取得，满足要求 3）。');
  } else {
    for (const hit of data.retrievableInternalDeclarations) {
      lines.push(
        `- \`${hit.name}\`（${hit.kind}）于 \`${hit.file}\`:${hit.line}:${hit.column}，范围：${hit.scope}`,
      );
    }
  }
  lines.push('', '## 合法排版声明保留证据（防整体剥除）');
  for (const retained of data.legalDeclarationsRetained) {
    lines.push(`- \`${retained.file}\`：${retained.sample}`);
  }
  lines.push('');
  return lines.join('\n');
}
