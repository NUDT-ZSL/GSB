import { writeFileSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';
import type { Plugin } from 'vite';
import { defineConfig } from 'vite';
import referenceManifest from './src/corpus/reference-baseline.json';
import { runPipeline, type CorpusMode, type PipelineOutput } from './src/engine/pipeline';
import type { ReferenceManifest } from './src/engine/types';


function resolveMode(commandMode?: string): CorpusMode {
  return commandMode === 'scale3x' ? 'scale3x' : 'baseline';
}

/** 构建期管线插件：语料 -> 规范化 -> 归属 -> 外化 CSS / 报告 / 发布说明。 */
function workbookPipelinePlugin(mode: CorpusMode): Plugin {
  let output: PipelineOutput | undefined;

  const plugin: Plugin = {
    name: 'workbook-pipeline',
    enforce: 'pre',
    buildStart() {
      output = runPipeline(mode, referenceManifest as ReferenceManifest);
    },
    generateBundle() {
      if (output === undefined) {
        return;
      }
      // 语料数据作为独立 JSON 资产，运行时 fetch，不进入首屏脚本/样式字节，
      // 使首屏字节在基准与三倍规模下保持稳定（要求 6 的 1.15x 上限）。
      this.emitFile({
        type: 'asset',
        fileName: 'workbook-data.json',
        source: JSON.stringify(sanitizeForBrowser(output)),
      });
      this.emitFile({
        type: 'asset',
        fileName: 'assets/workbook-attribution.css',
        source: minifyCss(output.stylesheet.css),
      });
      this.emitFile({
        type: 'asset',
        fileName: 'attribution-report.json',
        source: JSON.stringify(output.report, null, 2),
      });
      this.emitFile({
        type: 'asset',
        // 对外产物中不得出现内部名称：仅保留不含名称的计数与处理结论，
        // 带名称的逐条剥离记录写入产物之外的 release-audit/ 目录（要求 3、8）。
        fileName: 'normalize-summary.json',
        source: JSON.stringify(
          {
            corpusId: output.corpusId,
            strippedCount: output.normalized.stripped.length,
            rehomedCount: output.normalized.rehomed.length,
            note: 'name-bearing details are kept outside the hosted artifacts',
          },
          null,
          2,
        ),
      });
    },
    closeBundle() {
      if (output === undefined) {
        return;
      }
      const outDir = join(process.cwd(), 'dist');
      mkdirSync(outDir, { recursive: true });
      const localAuditDir = join(process.cwd(), 'release-audit');
      mkdirSync(localAuditDir, { recursive: true });
      writeFileSync(
        join(outDir, 'pipeline-meta.json'),
        JSON.stringify(
          {
            mode: output.mode,
            corpusId: output.corpusId,
            fragmentCount: output.report.stats.fragmentCount,
            elementCount: output.report.stats.elementCount,
            textNodeCount: output.report.stats.textNodeCount,
            emptyFragmentCount: output.report.stats.emptyFragmentCount,
            mismatchedElements: output.verify.mismatchedElements,
            crossViewFlipElements: output.flips.flipElements,
            insertionOrder: output.insertionOrder ?? null,
          },
          null,
          2,
        ),
      );
      writeFileSync(
        join(localAuditDir, `normalize-detail.${output.mode}.json`),
        JSON.stringify(
          {
            corpusId: output.corpusId,
            mode: output.mode,
            stripped: output.normalized.stripped,
            rehomed: output.normalized.rehomed,
            note: '本地审计文件，不进入 dist，不随静态托管对外发布',
          },
          null,
          2,
        ),
      );
    },
  };
  return plugin;
}

/** 仅针对引擎外化样式表的安全最小化：去注释、去多余空白，不改写任何声明取值。 */
function minifyCss(css: string): string {
  return css
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/\s*([{}:;,])\s*/g, '$1')
    .replace(/\s+/g, ' ')
    .trim();
}

/** 浏览器侧仅暴露归属结论与渲染所需数据，剥离内部名称与调试痕迹。 */
function sanitizeForBrowser(output: PipelineOutput): unknown {
  return {
    corpusId: output.corpusId,
    mode: output.mode,
    fragments: output.fragments,
    report: output.report,
    css: output.stylesheet.css,
    elementValues: output.stylesheet.elementValues,
  };
}

export default defineConfig(({ mode: buildMode }) => {
  const corpusMode = resolveMode(buildMode);
  return {
    root: 'src/web',
    base: './',
    plugins: [workbookPipelinePlugin(corpusMode)],
    define: {
      // 浏览器产物不内嵌内部名称清单：剥离在构建期完成，运行时清单为空集合。
      __WB_INTERNAL_NAME_LIST__: '[]',
    },
    build: {
      outDir: join(process.cwd(), 'dist'),
      emptyOutDir: true,
      cssCodeSplit: false,
      minify: 'esbuild',
      rollupOptions: {
        input: {
          catalog: join(process.cwd(), 'src/web/catalog.html'),
          article: join(process.cwd(), 'src/web/article.html'),
          formula: join(process.cwd(), 'src/web/formula.html'),
        },
        output: {
          manualChunks: undefined,
        },
      },
    },
  };
});
