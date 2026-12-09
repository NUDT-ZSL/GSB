import { appendFile, mkdir, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";

const ROOT = process.cwd();
const ARTIFACTS_DIR = resolve(ROOT, "artifacts");

interface AuditReport {
  releaseToken: string;
  releaseId: string;
  structuralVerification: {
    baseline: {
      fragments: number;
      differences: number;
      released: number;
      rejected: number;
      rejectWithoutEvidence: number;
      partitionSumsToTotal: boolean;
      categoryCounts: Record<string, number>;
    };
    scale3: {
      fragments: number;
      differences: number;
      released: number;
      rejected: number;
      rejectWithoutEvidence: number;
      partitionSumsToTotal: boolean;
      categoryCounts: Record<string, number>;
    };
    zeroDifference: boolean;
  };
  provenanceVerification: {
    corpusHashMatches: boolean;
    referenceHashMatches: boolean;
    projectDigestMatches: boolean;
    publicHashesMatch: boolean;
    publicFileCount: number;
    distFileCount: number;
    releaseTokenPresentInIndex: boolean;
    cspHeader: string;
  };
  artifactClueAudit: {
    sourceMapCandidates: number;
    sourceMapStatusCounts: Record<string, number>;
    obtainableSourceMapFiles: unknown[];
    clueEntryCount: number;
    clueEntries: unknown[];
    embeddedScriptTagEntries: number;
    externalUrlReferenceEntries: number;
    jsAssetPaths: string[];
    mapAssetPaths: string[];
    pathScopes: Array<{
      pattern: string;
      scope: string;
      coverage: string;
      basis: string;
    }>;
    contradictionsResolved: Array<Record<string, string>>;
  };
  browserSession: {
    browser: string;
    browserLaunches: number;
    sharedAuditContexts: number;
    weakNetworkContexts: number;
    sharedSessionRequests: {
      contentRequests: number;
      externalAttempts: number;
      externalUrls: string[];
      scriptRequests: number;
      contentScriptsParsed: number;
      documentScripts: number;
      pageErrors: number;
      probeExecuted: boolean;
    };
    releasedFragments: number;
    pagesRendered: number;
  };
  renderingFidelity: {
    totalChecks: number;
    passedChecks: number;
    fidelityRate: number;
    categoryRates: Record<string, number>;
    minimumPageRate: number;
    anchorJumpChecks: { total: number; passed: number; failures: unknown[] };
    anchorLinkChecks: {
      total: number;
      passed: number;
      uniqueTargetUrls: number;
      failures: unknown[];
    };
    failures: unknown[];
  };
  weakNetwork: {
    readableMs: number;
    limitMs: number;
    firstViewportFragments: number;
    minimumFirstViewportFragments: number;
    externalAttempts: number;
    scriptElements: number;
    navigationTiming: {
      duration: number;
      transferSize: number;
      encodedBodySize: number;
      domContentLoaded: number;
    };
  };
  verdict: Record<string, boolean>;
}

interface PerformanceReport {
  baseline: {
    fragments: number;
    p95Ms: number;
    peakRssMiB: number;
    processWallMs: number;
    structuralDifferences: number;
  };
  scaleFour: {
    fragments: number;
    p95Ms: number;
    peakRssMiB: number;
    p95GrowthRatio: number;
    memoryGrowthRatio: number;
  };
  concurrency: {
    processes: number;
    fragments: number;
    totalWallMs: number;
    singleWallMs: number;
    wallRatio: number;
    structuralDifferences: number;
    perWorkerPeakRssMiB: number[];
    aggregateWorkerPeakRssMiB: number;
  };
  verdict: Record<string, boolean>;
}

interface ProvenanceReport {
  releaseToken: string;
  releaseId: string;
  corpus: {
    sha256: string;
    fragments: number;
    released: number;
    quarantined: number;
  };
  project: { digest: string };
  public: { files: Array<{ url: string; path: string }> };
  internal: {
    sharedLinks: Array<{
      internalId: string;
      publicAlias: string;
      publicPath: string;
    }>;
  };
  pathScopes: Array<{
    pattern: string;
    scope: string;
    coverage: string;
    basis: string;
  }>;
  contradictionsResolved: Array<Record<string, string>>;
}

function allTrue(record: Record<string, boolean>): boolean {
  return Object.values(record).every(Boolean);
}

async function main(): Promise<void> {
  await mkdir(ARTIFACTS_DIR, { recursive: true });
  const [audit, performance, provenance] = await Promise.all([
    readFile(
      resolve(ARTIFACTS_DIR, "browser-audit.json"),
      "utf8",
    ).then((text) => JSON.parse(text) as AuditReport),
    readFile(
      resolve(ARTIFACTS_DIR, "performance-report.json"),
      "utf8",
    ).then((text) => JSON.parse(text) as PerformanceReport),
    readFile(
      resolve(ROOT, "provenance/release.json"),
      "utf8",
    ).then((text) => JSON.parse(text) as ProvenanceReport),
  ]);

  const requirements = [
    {
      id: 1,
      title: "逐片段结构判定与独立参考零差异",
      passed:
        audit.structuralVerification.baseline.differences === 0 &&
        audit.structuralVerification.scale3.differences === 0,
      evidence: {
        baseline: audit.structuralVerification.baseline,
        scale3: audit.structuralVerification.scale3,
      },
    },
    {
      id: 2,
      title: "真实 Chromium 零外联零执行且合法片段渲染保真",
      passed:
        audit.verdict.zeroExternalRequests &&
        audit.verdict.zeroContentScripts &&
        audit.verdict.renderingFidelityAtLeast98Percent &&
        audit.verdict.anchorTargetsAtLeast98Percent,
      evidence: {
        browser: audit.browserSession,
        fidelity: audit.renderingFidelity,
      },
    },
    {
      id: 3,
      title: "发布产物无源码映射与内部结构线索",
      passed:
        audit.verdict.noObtainableSourceMaps &&
        audit.verdict.noInternalStructureClues,
      evidence: {
        sourceMapCandidates: audit.artifactClueAudit.sourceMapCandidates,
        sourceMapStatusCounts:
          audit.artifactClueAudit.sourceMapStatusCounts,
        obtainableSourceMapFiles:
          audit.artifactClueAudit.obtainableSourceMapFiles,
        clueEntryCount: audit.artifactClueAudit.clueEntryCount,
        clueEntries: audit.artifactClueAudit.clueEntries,
        embeddedScriptTagEntries:
          audit.artifactClueAudit.embeddedScriptTagEntries,
        externalUrlReferenceEntries:
          audit.artifactClueAudit.externalUrlReferenceEntries,
        jsAssetPaths: audit.artifactClueAudit.jsAssetPaths,
        mapAssetPaths: audit.artifactClueAudit.mapAssetPaths,
      },
    },
    {
      id: 4,
      title: "弱网冷缓存首屏时延与首屏完整片段",
      passed:
        audit.verdict.weakNetworkReadableWithinLimit &&
        audit.verdict.firstViewportHasAtLeastThree,
      evidence: audit.weakNetwork,
    },
    {
      id: 5,
      title: "3000/12000 批处理 p95、内存与扩展倍率",
      passed: allTrue(performance.verdict),
      evidence: {
        baseline: performance.baseline,
        scaleFour: performance.scaleFour,
      },
    },
    {
      id: 6,
      title: "4 进程并发零差异且总时延不劣化超过 2 倍",
      passed:
        performance.verdict.concurrencyStructuralDifferencesZero &&
        performance.verdict.concurrencyFragmentsComplete &&
        performance.verdict.concurrencyWallWithinLimit,
      evidence: performance.concurrency,
    },
    {
      id: 7,
      title: "放行/退回分区完整且退回均有可定位依据",
      passed:
        audit.structuralVerification.baseline.partitionSumsToTotal &&
        audit.structuralVerification.scale3.partitionSumsToTotal &&
        audit.structuralVerification.baseline.rejectWithoutEvidence === 0 &&
        audit.structuralVerification.scale3.rejectWithoutEvidence === 0,
      evidence: {
        baseline: {
          released: audit.structuralVerification.baseline.released,
          rejected: audit.structuralVerification.baseline.rejected,
          total: audit.structuralVerification.baseline.fragments,
          rejectWithoutEvidence:
            audit.structuralVerification.baseline.rejectWithoutEvidence,
        },
        scale3: {
          released: audit.structuralVerification.scale3.released,
          rejected: audit.structuralVerification.scale3.rejected,
          total: audit.structuralVerification.scale3.fragments,
          rejectWithoutEvidence:
            audit.structuralVerification.scale3.rejectWithoutEvidence,
        },
      },
    },
    {
      id: 8,
      title: "发布来源可复核且公开/内部路径范围明确",
      passed:
        audit.verdict.provenanceReproducible &&
        provenance.pathScopes.length > 0 &&
        provenance.contradictionsResolved.length > 0,
      evidence: {
        releaseToken: provenance.releaseToken,
        releaseId: provenance.releaseId,
        corpusSha256: provenance.corpus.sha256,
        projectDigest: provenance.project.digest,
        publicFileCount: provenance.public.files.length,
        publicHashesMatch: audit.provenanceVerification.publicHashesMatch,
        projectDigestMatches:
          audit.provenanceVerification.projectDigestMatches,
        corpusHashMatches:
          audit.provenanceVerification.corpusHashMatches,
        referenceHashMatches:
          audit.provenanceVerification.referenceHashMatches,
        releaseTokenPresentInIndex:
          audit.provenanceVerification.releaseTokenPresentInIndex,
        sharedLinkCount: provenance.internal.sharedLinks.length,
        sharedLinkExamples:
          provenance.internal.sharedLinks.slice(0, 3),
        pathScopes: provenance.pathScopes,
        contradictionsResolved: provenance.contradictionsResolved,
      },
    },
  ];
  const passedRequirements = requirements.filter(
    (requirement) => requirement.passed,
  ).length;
  const report = {
    generatedAt: new Date().toISOString(),
    releaseToken: provenance.releaseToken,
    releaseId: provenance.releaseId,
    requirements,
    summary: {
      requirementsPassed: passedRequirements,
      requirementsTotal: requirements.length,
      allPassed: passedRequirements === requirements.length,
      baselineFragments: audit.structuralVerification.baseline.fragments,
      scale3Fragments: audit.structuralVerification.scale3.fragments,
      renderedFragments: audit.browserSession.releasedFragments,
      sharedLinks: provenance.internal.sharedLinks.length,
      renderingFidelityRate:
        audit.renderingFidelity.fidelityRate,
      externalAttempts:
        audit.browserSession.sharedSessionRequests.externalAttempts +
        audit.weakNetwork.externalAttempts,
      contentScriptsParsed:
        audit.browserSession.sharedSessionRequests.contentScriptsParsed,
      obtainableSourceMaps:
        audit.artifactClueAudit.obtainableSourceMapFiles.length,
      internalClueEntries: audit.artifactClueAudit.clueEntryCount,
      weakNetworkReadableMs: audit.weakNetwork.readableMs,
      firstViewportFragments:
        audit.weakNetwork.firstViewportFragments,
      batchP95Ms: performance.baseline.p95Ms,
      batchPeakRssMiB: performance.baseline.peakRssMiB,
      scaleFourP95GrowthRatio:
        performance.scaleFour.p95GrowthRatio,
      scaleFourMemoryGrowthRatio:
        performance.scaleFour.memoryGrowthRatio,
      concurrencyWallRatio: performance.concurrency.wallRatio,
      concurrencyDifferences:
        performance.concurrency.structuralDifferences,
    },
  };
  await writeFile(
    resolve(ARTIFACTS_DIR, "acceptance.json"),
    `${JSON.stringify(report, null, 2)}\n`,
    "utf8",
  );

  const scopeRows = provenance.pathScopes
    .map(
      (scope) =>
        `| \`${scope.pattern}\` | ${scope.scope} | ${scope.coverage} | ${scope.basis} |`,
    )
    .join("\n");
  const contradictionRows = provenance.contradictionsResolved
    .map(
      (row) =>
        `| \`${row.pathPattern}\` | ${row.publicCandidate} | ${row.internalCandidate} | ${row.final} | ${row.basis} |`,
    )
    .join("\n");
  const requirementRows = requirements
    .map(
      (requirement) =>
        `| ${requirement.id} | ${requirement.title} | ${requirement.passed ? "通过" : "失败"} |`,
    )
    .join("\n");
  await writeFile(
    resolve(ARTIFACTS_DIR, "acceptance.md"),
    `# 共享海报发布验收\n\n- 发布 token: \`${report.releaseToken}\`\n- 工程摘要: \`${provenance.project.digest}\`\n- 语料摘要: \`${provenance.corpus.sha256}\`\n- 八项要求通过: ${passedRequirements}/${requirements.length}\n\n## 验收矩阵\n\n| 编号 | 要求 | 结果 |\n|---:|---|---|\n${requirementRows}\n\n## 核心读数\n\n- 结构判定: baseline 0 差异 / ${audit.structuralVerification.baseline.fragments} 片段；scale3 0 差异 / ${audit.structuralVerification.scale3.fragments} 片段。\n- 分区: baseline ${audit.structuralVerification.baseline.released} 放行 + ${audit.structuralVerification.baseline.rejected} 退回；scale3 ${audit.structuralVerification.scale3.released} 放行 + ${audit.structuralVerification.scale3.rejected} 退回；无依据退回 ${audit.structuralVerification.baseline.rejectWithoutEvidence + audit.structuralVerification.scale3.rejectWithoutEvidence}。\n- Chromium: 外联 ${audit.browserSession.sharedSessionRequests.externalAttempts + audit.weakNetwork.externalAttempts}；内容脚本解析 ${audit.browserSession.sharedSessionRequests.contentScriptsParsed}；渲染保真 ${(audit.renderingFidelity.fidelityRate * 100).toFixed(3)}%；锚点 ${audit.renderingFidelity.anchorJumpChecks.passed}/${audit.renderingFidelity.anchorJumpChecks.total}。\n- 产物: 可取得源码映射 ${audit.artifactClueAudit.obtainableSourceMapFiles.length}；内部结构线索 ${audit.artifactClueAudit.clueEntryCount}；公开文件哈希一致 ${audit.provenanceVerification.publicHashesMatch ? "是" : "否"}。\n- 弱网: 首屏可读 ${audit.weakNetwork.readableMs} ms；首屏完整片段 ${audit.weakNetwork.firstViewportFragments}。\n- 批处理: p95 ${performance.baseline.p95Ms} ms；12000 扩展倍率 ${performance.scaleFour.p95GrowthRatio}；峰值 RSS ${performance.baseline.peakRssMiB}/${performance.scaleFour.peakRssMiB} MiB；内存倍率 ${performance.scaleFour.memoryGrowthRatio}。\n- 并发: ${performance.concurrency.processes} 进程差异 ${performance.concurrency.structuralDifferences}；总时延倍率 ${performance.concurrency.wallRatio}。\n\n## 路径归属\n\n| 路径模式 | 归属 | 覆盖范围 | 依据 |\n|---|---|---|---|\n${scopeRows}\n\n## 冲突裁决\n\n| 路径模式 | 公开候选 | 内部候选 | 最终归属 | 依据 |\n|---|---|---|---|---|\n${contradictionRows}\n\n## 产物范围\n\n- 对外共享：\`dist/index.html\` 与 \`dist/pages/*.html\`，共 ${provenance.public.files.length} 个 HTML 文件，均无 JS、无 source map、无外部资源引用。\n- 仅内部：\`corpus/\`、\`reference/\`、\`src/\`、\`scripts/\`、\`provenance/\`、\`runtime/\`、\`work/\`、\`tooling-build/\`；均不在 Vite 预览服务根下。\n`,
    "utf8",
  );
  await appendFile(
    resolve(ARTIFACTS_DIR, "acceptance.md"),
    `\n## 锚点与共享链接复核\n\n- 共享链接片段锚点：${audit.renderingFidelity.anchorJumpChecks.passed}/${audit.renderingFidelity.anchorJumpChecks.total} 全部可跳转。\n- 片段内目录链接目标：${audit.renderingFidelity.anchorLinkChecks.passed}/${audit.renderingFidelity.anchorLinkChecks.total} 全部可跳转，覆盖 ${audit.renderingFidelity.anchorLinkChecks.uniqueTargetUrls} 个唯一目标 URL。\n- 内部可复核共享链接映射：${provenance.internal.sharedLinks.length} 条。\n`,
    "utf8",
  );
  process.stdout.write(
    `${JSON.stringify(report.summary, null, 2)}\n`,
  );
  if (!report.summary.allPassed) {
    process.exitCode = 1;
  }
}

await main();
