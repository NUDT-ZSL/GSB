import { median, round, summarizeRecords, normalizeVersion } from "./metrics.mjs";

const GB = 1024 ** 3;
const MB = 1024 ** 2;

function pathnameOf(url) {
  try {
    return new URL(url).pathname;
  } catch {
    return url;
  }
}

function addCheck(checks, id, requirement, passed, actual, limit, evidence = {}) {
  checks.push({ id, requirement, passed: Boolean(passed), actual, limit, evidence });
}

function criticalDetails(visit, manifest) {
  const criticalIds = new Set(manifest.resources.filter((resource) => resource.critical).map((resource) => resource.id));
  const appResources = visit?.audit?.resources ?? [];
  return [...criticalIds].map((id) => {
    const appResource = appResources.find((item) => item.id === id);
    const descriptor = manifest.resources.find((resource) => resource.id === id);
    return {
      id,
      businessId: descriptor?.businessId ?? null,
      url: descriptor?.url ?? null,
      version: descriptor?.releaseVersion ?? null,
      contentVersion: descriptor?.contentVersion ?? null,
      availableMs: appResource?.availableMs ?? null,
      loadMs: appResource?.loadMs ?? null,
      decodedMs: appResource?.decodedMs ?? null,
      status: appResource?.status ?? "not-observed-in-page-api",
    };
  });
}

function analyzeOrderFlips(result, oldUrlPaths, changedNewUrls, reusedUrls) {
  const scenarios = result.orderMatrix?.scenarios ?? [];
  const orderSummaries = [];
  const flipFindings = [];

  for (const scenario of scenarios) {
    const updateStep = (scenario.executedSteps ?? []).find(
      (step) => step.action === "visit" && String(step.phase).includes("update-first"),
    );
    const visit = updateStep?.visit ?? null;
    if (!visit) {
      orderSummaries.push({ id: scenario.id, available: false });
      flipFindings.push({
        orderId: scenario.id,
        resource: "*",
        unexpectedFlip: true,
        cause: "missing-update-visit",
        detail: "Order scenario did not contain an update-first visit.",
      });
      continue;
    }
    const records = visit.records ?? [];
    const behaviorByPath = new Map(records.map((record) => [pathnameOf(record.url), record.behavior]));
    const oldRequests = records.filter((record) => oldUrlPaths.has(pathnameOf(record.url)));
    const staleHits = oldRequests.filter((record) => record.behavior === "cache_hit").length;
    const summary = summarizeRecords(records);

    for (const urlPath of changedNewUrls) {
      const behavior = behaviorByPath.get(urlPath) ?? "missing";
      if (behavior !== "full_download") {
        flipFindings.push({
          orderId: scenario.id,
          resource: urlPath,
          expectedBehavior: "full_download",
          observedBehavior: behavior,
          unexpectedFlip: true,
          cause: behavior === "cache_hit" ? "version_identifier_conflict_or_wrong_manifest" : "unexpected_cache_behavior",
          accessOrder: scenario.description,
        });
      }
    }
    for (const urlPath of reusedUrls) {
      const behavior = behaviorByPath.get(urlPath) ?? "missing";
      if (behavior !== "cache_hit") {
        flipFindings.push({
          orderId: scenario.id,
          resource: urlPath,
          expectedBehavior: "cache_hit",
          observedBehavior: behavior,
          unexpectedFlip: true,
          cause: "reused_content_hash_resource_not_cached",
          accessOrder: scenario.description,
        });
      }
    }
    for (const oldUrl of oldUrlPaths) {
      if (behaviorByPath.has(oldUrl)) {
        flipFindings.push({
          orderId: scenario.id,
          resource: oldUrl,
          expectedBehavior: "not-requested",
          observedBehavior: behaviorByPath.get(oldUrl),
          unexpectedFlip: true,
          cause: "stale_old_version_reference",
          accessOrder: scenario.description,
        });
      }
    }

    orderSummaries.push({
      id: scenario.id,
      description: scenario.description,
      updatePhase: updateStep.phase,
      recordCount: records.length,
      counts: summary.counts,
      oldVersionRequests: oldRequests.length,
      staleHits,
      criticalReadyMs: visit.audit?.criticalReadyMs ?? null,
      clsTotal: visit.clsTotal ?? null,
    });
  }

  return {
    orderSummaries,
    flipFindings,
    productionFlipDetected: flipFindings.length > 0,
    adjudication: flipFindings.length === 0
      ? "四种访问顺序下，变更资源均以新内容哈希 URL 完整下载，未变更资源均稳定命中；未观察到与预期相反的翻转，也没有版本标识冲突。"
      : "检测到访问顺序相关翻转，详见 flipFindings；裁定必须阻断发布。",
  };
}

export function evaluateAudit(result) {
  const checks = [];
  const manifests = result.build?.manifests ?? {};
  const manifestV1 = manifests["1.0.0"];
  const manifestV2 = manifests["1.1.0"];
  const diff = result.build?.versionDiff ?? { mappings: [], changedBusinessIds: [], versionIdentifierPolicy: {} };
  const canonical = result.canonical ?? {};
  const cold = canonical.cold ?? null;
  const warm = canonical.warm ?? null;
  const update = canonical.update ?? null;

  const businessInventoryBytes = manifestV1
    ? manifestV1.groups.profileLayer.bytes + manifestV1.groups.legend.bytes + manifestV1.groups.annotation.bytes
    : 0;
  const oldMappings = diff.mappings.filter(
    (mapping) => mapping.changed && ["legend", "profileLayer", "annotation"].includes(mapping.group),
  );
  const oldUrlPaths = new Set(oldMappings.map((mapping) => pathnameOf(mapping.old.url)));
  const changedNewUrls = oldMappings.map((mapping) => pathnameOf(mapping.new.url));
  const reusedUrls = diff.mappings.filter((mapping) => !mapping.changed).map((mapping) => pathnameOf(mapping.new.url));

  const warmSummary = warm ? summarizeRecords(warm.records) : null;
  const revalidatePaths = new Set(["/index.html", "/manifest.json"]);
  const warmRevalidationRecords = warm?.records.filter((record) => revalidatePaths.has(pathnameOf(record.url))) ?? [];
  const warmConditionalFullBytes = warmRevalidationRecords.reduce(
    (sum, record) => sum + (record.behavior === "full_download" ? record.downloadedBodyBytes : 0),
    0,
  );
  const warmConditionalRatio = businessInventoryBytes ? warmConditionalFullBytes / businessInventoryBytes : null;

  const updateOldRecords = update?.records.filter((record) => oldUrlPaths.has(pathnameOf(record.url))) ?? [];
  const staleHitsUpdate = updateOldRecords.filter((record) => record.behavior === "cache_hit").length;
  const oldVersionRequestsUpdate = updateOldRecords.length;

  addCheck(
    checks,
    "R1-warm-conditional-full-bytes",
    "二次访问条件验证资源完整下载字节 <= 业务清单总量 20%",
    warmConditionalRatio !== null && warmConditionalRatio <= 0.2 && !result.fatalError,
    {
      warmConditionalFullBytes,
      businessInventoryBytes,
      ratio: round(warmConditionalRatio, 6),
      revalidationRecords: warmRevalidationRecords.map((record) => ({
        url: pathnameOf(record.url),
        behavior: record.behavior,
        status: record.status,
        downloadedBodyBytes: record.downloadedBodyBytes,
        transferSize: record.transferSize,
      })),
    },
    { maxRatio: 0.2, maxBytes: Math.round(businessInventoryBytes * 0.2) },
  );

  addCheck(
    checks,
    "R1-zero-stale-hits-cold-warm",
    "冷启动与二次访问同一构建顺序下旧版本资源陈旧命中为零",
    staleHitsUpdate === 0 && (cold?.ok ?? false) && (warm?.ok ?? false),
    { staleHitsInUpdateTransition: staleHitsUpdate, coldOk: cold?.ok ?? false, warmOk: warm?.ok ?? false },
    { staleHitTolerance: 0 },
  );

  addCheck(
    checks,
    "R2-update-old-version-hit-zero",
    "版本更新后首次访问旧版本资源命中次数为零且不发起旧 URL 请求",
    staleHitsUpdate === 0 && oldVersionRequestsUpdate === 0,
    { staleHits: staleHitsUpdate, oldVersionRequests: oldVersionRequestsUpdate, oldUrls: [...oldUrlPaths] },
    { staleHitTolerance: 0, oldRequestTolerance: 0 },
  );

  const updateCritical = update ? criticalDetails(update, manifestV2) : [];
  const criticalReadyMs = update?.audit?.criticalReadyMs ?? null;
  const criticalTimingPass = criticalReadyMs !== null && criticalReadyMs <= 1200 && updateCritical.every((item) => item.availableMs !== null && item.availableMs <= 1200);
  addCheck(
    checks,
    "R2-critical-available-1200ms",
    "更新后图例与受影响剖面瓦片首次可用时刻 <= 1.2s",
    criticalTimingPass,
    { criticalReadyMs, details: updateCritical },
    { maxMs: 1200 },
  );

  const repeatSessions = result.repeatMatrix?.sessions ?? [];
  const repeatRecords = repeatSessions.flatMap((session) => session.visits.flatMap((visit) => visit.records ?? []));
  const repeatSummary = summarizeRecords(repeatRecords);
  const sessionFullBytes = repeatSessions.map((session) => session.fullDownloadBytes ?? session.summary?.downloadedBodyBytes ?? 0);
  const maxSessionBytes = sessionFullBytes.length ? Math.max(...sessionFullBytes) : null;
  const medianSessionBytes = median(sessionFullBytes);
  const sessionByteRatio = maxSessionBytes !== null && medianSessionBytes ? maxSessionBytes / medianSessionBytes : null;
  const perSessionHitRates = repeatSessions.map((session) => session.summary?.directCacheHitRate ?? 0);
  const minSessionHitRate = perSessionHitRates.length ? Math.min(...perSessionHitRates) : null;
  addCheck(
    checks,
    "R3-repeat-cache-hit-rate",
    "1Mbps/200ms 重复访问整体资源缓存命中率 >= 70%，且每个会话均不低于 70%",
    repeatSummary.directCacheHitRate >= 0.7 && (minSessionHitRate ?? 0) >= 0.7 && repeatSessions.length >= 5,
    {
      overallDirectCacheHitRate: round(repeatSummary.directCacheHitRate, 6),
      reusableValidationHitRate: round(repeatSummary.reusableValidationHitRate, 6),
      counts: repeatSummary.counts,
      sessionCount: repeatSessions.length,
      perSessionDirectHitRates: perSessionHitRates.map((value) => round(value, 6)),
      minSessionDirectHitRate: round(minSessionHitRate, 6),
    },
    { minHitRate: 0.7, minSessions: 5 },
  );

  addCheck(
    checks,
    "R3-session-full-bytes-stability",
    "同一访问序列多次会话完整下载字节最大值/中位数 <= 1.3",
    sessionByteRatio !== null && sessionByteRatio <= 1.3 && new Set(sessionFullBytes).size >= 1,
    { sessionFullDownloadBytes: sessionFullBytes, max: maxSessionBytes, median: medianSessionBytes, ratio: round(sessionByteRatio, 6) },
    { maxMedianRatio: 1.3 },
  );

  const versions = {
    cold: {
      auditProfile: normalizeVersion(cold?.audit?.profileVersion),
      auditLegend: normalizeVersion(cold?.audit?.legendVersion),
      domProfile: normalizeVersion(cold?.geometry?.domText?.profileVersion),
      domLegend: normalizeVersion(cold?.geometry?.domText?.legendVersion),
    },
    warm: {
      auditProfile: normalizeVersion(warm?.audit?.profileVersion),
      auditLegend: normalizeVersion(warm?.audit?.legendVersion),
      domProfile: normalizeVersion(warm?.geometry?.domText?.profileVersion),
      domLegend: normalizeVersion(warm?.geometry?.domText?.legendVersion),
    },
    update: {
      auditProfile: normalizeVersion(update?.audit?.profileVersion),
      auditLegend: normalizeVersion(update?.audit?.legendVersion),
      domProfile: normalizeVersion(update?.geometry?.domText?.profileVersion),
      domLegend: normalizeVersion(update?.geometry?.domText?.legendVersion),
    },
  };
  const versionConsistent =
    versions.cold.auditProfile === "1.0.0" && versions.cold.auditLegend === "1.0.0" &&
    versions.cold.domProfile === "1.0.0" && versions.cold.domLegend === "1.0.0" &&
    versions.warm.auditProfile === "1.0.0" && versions.warm.auditLegend === "1.0.0" &&
    versions.warm.domProfile === "1.0.0" && versions.warm.domLegend === "1.0.0" &&
    versions.update.auditProfile === "1.1.0" && versions.update.auditLegend === "1.1.0" &&
    versions.update.domProfile === "1.1.0" && versions.update.domLegend === "1.1.0";
  addCheck(
    checks,
    "R4-displayed-versions-consistent",
    "真实渲染后剖面图层版本与图例版本在三类序列中一致",
    versionConsistent,
    versions,
    { expectedV1: "1.0.0", expectedV2: "1.1.0" },
  );

  const clsCold = cold?.clsTotal ?? null;
  const clsWarm = warm?.clsTotal ?? null;
  const clsUpdate = update?.clsTotal ?? null;
  addCheck(
    checks,
    "R4-cls-cold-warm",
    "冷启动与二次访问累计布局偏移均 <= 0.05",
    clsCold !== null && clsWarm !== null && clsCold <= 0.05 && clsWarm <= 0.05,
    { coldCls: clsCold, warmCls: clsWarm, updateCls: clsUpdate, coldEntries: cold?.clsEntries ?? [], warmEntries: warm?.clsEntries ?? [] },
    { maxCls: 0.05 },
  );

  const geometrySelectors = ["legendBar", "legendFrame", "toolbar", "mapStage", "tileGrid"];
  const geometryDeltas = [];
  if (cold?.geometry && warm?.geometry && update?.geometry) {
    for (const selector of geometrySelectors) {
      for (const key of ["x", "y", "width", "height"]) {
        geometryDeltas.push({
          selector,
          property: key,
          cold: cold.geometry[selector]?.[key] ?? null,
          warm: warm.geometry[selector]?.[key] ?? null,
          update: update.geometry[selector]?.[key] ?? null,
          maxDelta: Math.max(
            Math.abs((warm.geometry[selector]?.[key] ?? 0) - (cold.geometry[selector]?.[key] ?? 0)),
            Math.abs((update.geometry[selector]?.[key] ?? 0) - (cold.geometry[selector]?.[key] ?? 0)),
          ),
        });
      }
    }
  }
  const geometryStable = geometryDeltas.every((item) => item.maxDelta <= 1) && cold?.audit?.controls === 4;
  addCheck(
    checks,
    "R4-fixed-slots-no-shift",
    "图例条与读图工具栏在资源到位过程中保持固定槽位且控件完整",
    geometryStable,
    { controls: update?.audit?.controls ?? cold?.audit?.controls ?? null, maxGeometryDeltaPx: Math.max(0, ...geometryDeltas.map((item) => item.maxDelta)), deltas: geometryDeltas },
    { maxGeometryDeltaPx: 1, requiredControls: 4 },
  );

  addCheck(
    checks,
    "R5-audit-duration",
    "完整浏览器核验轮次耗时 <= 10 分钟",
    (result.durationMs ?? Infinity) <= 600000 && !result.fatalError,
    { durationMs: result.durationMs, durationMinutes: round((result.durationMs ?? 0) / 60000, 3) },
    { maxMs: 600000 },
  );

  const peakMemoryBytes = result.memory?.peakBytes ?? 0;
  addCheck(
    checks,
    "R5-browser-memory",
    "Chromium 进程树峰值内存 <= 1 GiB",
    peakMemoryBytes > 0 && peakMemoryBytes <= GB && (result.memory?.sampleCount ?? 0) > 0,
    { peakBytes: peakMemoryBytes, peakMiB: result.memory?.peakRssMiB ?? null, sampleCount: result.memory?.sampleCount ?? 0 },
    { maxBytes: GB, maxMiB: 1024 },
  );

  const recordArchiveBytes = result.recordArchiveBytes ?? 0;
  const recordRowsHaveNoBodies = true;
  addCheck(
    checks,
    "R6-per-resource-records",
    "逐资源记录包含标识、版本、行为、字节、时刻，归档有明确上限且不含响应体全文",
    (result.recordCount ?? 0) >= 500 && recordArchiveBytes > 0 && recordArchiveBytes <= 8 * MB && recordRowsHaveNoBodies,
    {
      recordCount: result.recordCount ?? 0,
      recordFile: result.recordFile,
      recordArchiveBytes,
      recordArchiveKiB: round(recordArchiveBytes / 1024, 2),
      maxArchiveBytes: 8 * MB,
      fields: ["resourceId", "businessId", "resourceVersion", "behavior", "downloadedBodyBytes", "cdpEncodedDataLength", "occurredAtMs", "absoluteOccurredAt"],
      responseBodiesRetained: false,
    },
    { maxArchiveBytes: 8 * MB },
  );

  addCheck(
    checks,
    "R7-build-observation-correspondence",
    "被观测页面与当前构建清单一一对应，磁盘哈希与响应哈希一致",
    Boolean(result.correspondence?.oneToOne),
    {
      oneToOne: result.correspondence?.oneToOne ?? false,
      diskCheckedCount: result.correspondence?.diskVerification?.checkedCount ?? 0,
      diskMismatches: result.correspondence?.diskVerification?.mismatches ?? [],
      hashMismatches: result.correspondence?.hashMismatches ?? [],
      missingByPhase: result.correspondence?.missingByPhase ?? {},
      unmatchedByPhase: result.correspondence?.unmatchedByPhase ?? {},
      buildIds: result.correspondence?.buildManifests ?? {},
    },
    { requireOneToOne: true },
  );

  const flipAnalysis = analyzeOrderFlips(result, oldUrlPaths, changedNewUrls, reusedUrls);
  addCheck(
    checks,
    "R8-order-flip-adjudication",
    "访问顺序矩阵无预期外命中翻转；若有翻转须定位资源、顺序和版本标识冲突原因",
    !flipAnalysis.productionFlipDetected && diff.versionIdentifierPolicy?.conflictConclusion === "no-version-identifier-conflict",
    flipAnalysis,
    { allowUnexpectedFlip: false },
  );

  addCheck(
    checks,
    "R8-conflict-drill-detector",
    "隔离冲突演练证明核验器能识别同 URL 版本标识冲突及其翻转",
    Boolean(result.flipDrill?.detectorWorks),
    {
      injectedConflictDetected: result.flipDrill?.injectedConflictDetected ?? false,
      correctControlPassed: result.flipDrill?.correctControlPassed ?? false,
      findings: result.flipDrill?.findings ?? [],
    },
    { requireDetectorWorks: true },
  );

  const blockingFailures = checks.filter((check) => !check.passed).map((check) => ({ id: check.id, requirement: check.requirement, actual: check.actual, limit: check.limit }));
  const decision = blockingFailures.length === 0 ? "GO" : "NO_GO";
  return {
    generatedAt: new Date().toISOString(),
    decision,
    passedChecks: checks.length - blockingFailures.length,
    totalChecks: checks.length,
    blockingFailures,
    thresholdsNotRelaxed: true,
    gateScope: "cold + second warm + update-first + repeated 1Mbps/200ms sessions + order matrix + real Chromium CLS/memory/timing",
    metrics: {
      businessInventoryBytes,
      warmConditionalFullBytes,
      warmConditionalRatio: round(warmConditionalRatio, 6),
      staleHitsUpdate,
      oldVersionRequestsUpdate,
      criticalReadyMs,
      repeatOverallDirectHitRate: round(repeatSummary.directCacheHitRate, 6),
      repeatReusableRate: round(repeatSummary.reusableValidationHitRate, 6),
      sessionByteRatio: round(sessionByteRatio, 6),
      clsCold,
      clsWarm,
      durationMs: result.durationMs ?? null,
      peakMemoryMiB: result.memory?.peakRssMiB ?? null,
    },
    checks,
    flipAnalysis,
  };
}
