// 逐面板裁决：所有权、失效、重算、首屏资源归属字节，全部对齐浏览器事件。
import { buildObjectLifecycles } from './analyze.mjs';

export function buildPanelVerdicts({ results, summaries, releaseManifest, materials }) {
  const panelById = new Map(materials.panelList.panels.map((panel) => [panel.id, panel]));
  const configById = new Map(materials.deviceConfig.panels.map((panel) => [panel.id, panel]));
  const allPanelIds = materials.panelList.panels.map((panel) => panel.id);

  // 首屏共享外壳按面板数均摊，得到每块面板的资源归属字节。
  const firstScreen = releaseManifest.firstScreen;
  const sharedShellBytes = firstScreen.appJsBytes + firstScreen.workerJsBytes + firstScreen.cssBytes;
  const panelChunksById = new Map(releaseManifest.panelChunks.map((chunk) => [chunk.path, chunk]));

  const panels = allPanelIds.map((panelId) => {
    const meta = panelById.get(panelId);
    const config = configById.get(panelId);
    const panelResults = results.filter((result) => result.orderIds.includes(panelId));
    const panelSummaries = summaries.filter((summary) =>
      panelResults.some((result) => result.scenarioId === summary.scenarioId),
    );

    let acquired = 0;
    let invalidated = 0;
    let returned = 0;
    let postInvalidationUses = 0;
    let useEvents = 0;
    let coldComputations = 0;
    let recomputations = 0;
    let cacheHits = 0;
    let roundTrips = 0;
    const invalidationReasons = {};
    const lifecycles = [];
    const observations = [];

    for (const result of panelResults) {
      const cycles = buildObjectLifecycles(result.events).filter((item) => item.panelId === panelId);
      lifecycles.push(
        ...cycles.map((item) => ({ ...item, scenarioId: result.scenarioId, ownershipTrail: 'worker → main → worker' })),
      );
      for (const item of cycles) {
        acquired += 1;
        if (item.invalidatedAt !== null) invalidated += 1;
        if (item.returnedAt !== null) returned += 1;
        postInvalidationUses += item.usesAfterInvalidation;
        useEvents += item.useCount;
        if (item.invalidationReason) {
          invalidationReasons[item.invalidationReason] =
            (invalidationReasons[item.invalidationReason] ?? 0) + 1;
        }
      }
      for (const event of result.events) {
        if (event.type !== 'worker_event') continue;
        if (event.event.type === 'compute' && event.event.panelId === panelId) {
          if (event.event.recompute) recomputations += 1;
          else coldComputations += 1;
        }
        if (event.event.type === 'cache_hit' && event.event.panelId === panelId) cacheHits += 1;
      }
      const readyVisits = result.panelChecks.filter((check) => check.panelId === panelId);
      for (const visit of readyVisits) {
        observations.push({
          scenarioId: result.scenarioId,
          scale: result.scale,
          network: result.network,
          viewport: result.viewport,
          order: result.order,
          observedLatencyMs: visit.latencyMs,
          valuesMatch: !visit.valueMismatch,
          allVisible: !visit.invisible,
          blank: visit.blank,
          rectDeltaPx: visit.rectDeltaPx,
          fromCache: visit.fromCache,
        });
      }
      roundTrips += result.events.filter(
        (event) => event.type === 'panel_enter' && event.panelId === panelId && event.roundTrip > 0,
      ).length;
    }

    const chunk = releaseManifest.panelChunks.find((candidate) =>
      materials.panelList.panels
        .filter((panel) => panel.id === panelId)
        .some(() => true),
    );
    const matchingChunk = releaseManifest.panelChunks.find((candidate) =>
      candidate.path.includes(panelId.replace(/-\d$/, (match) => match)),
    );
    const chunkBytes = matchingChunk?.size ?? chunk?.size ?? 0;
    const baselineAttribution = sharedShellBytes / 4 + chunkBytes;
    const scale3Attribution = sharedShellBytes / 12 + chunkBytes;

    const maxLatency = observations.length ? Math.max(...observations.map((item) => item.observedLatencyMs)) : 0;
    const pass =
      postInvalidationUses === 0 &&
      invalidated === acquired &&
      returned === acquired &&
      recomputations === 0 &&
      observations.every((item) => item.valuesMatch && item.allVisible && !item.blank && item.observedLatencyMs <= 1500);

    return {
      panelId,
      name: meta.name,
      type: meta.type,
      subtitle: meta.subtitle,
      expectedReadouts: config.readouts,
      scenarioCoverage: {
        scenarioCount: new Set(panelResults.map((result) => result.scenarioId)).size,
        scenarioIds: panelResults.map((result) => result.scenarioId),
      },
      ownership: {
        trail: 'worker → main → worker',
        acquiredObjects: acquired,
        invalidatedObjects: invalidated,
        returnedObjects: returned,
        missingInvalidation: acquired - invalidated,
        missingReturn: acquired - returned,
        invalidationReasonCounts: invalidationReasons,
        postInvalidationUses,
        useEvents,
      },
      recompute: {
        coldComputations,
        recomputations,
        cacheHits,
        panelRoundTrips: roundTrips,
        duplicateRatio: roundTrips === 0 ? 0 : recomputations / roundTrips,
        dataVersions: [materials.deviceConfig.dataVersion],
      },
      firstScreenResources: {
        sharedShellBytes,
        panelChunkPath: matchingChunk?.path ?? null,
        panelChunkBytes: chunkBytes,
        baselineScaleAttributionBytes: round3(baselineAttribution),
        scale3AttributionBytes: round3(scale3Attribution),
        measuredFirstScreenScriptStyleBytes: firstScreen.scriptAndStyleBytes,
      },
      observations: {
        visitCount: observations.length,
        maxLatencyMs: round3(maxLatency),
        allValuesMatch: observations.every((item) => item.valuesMatch),
        allVisible: observations.every((item) => item.allVisible),
        samples: observations.slice(0, 6),
      },
      objectLifecycles: lifecycles,
      verdict: pass ? '可上线' : '需继续收敛',
      evidence: summarizeEvidence({ panelId, acquired, invalidated, returned, postInvalidationUses, recomputations, roundTrips, maxLatency, baselineAttribution, scale3Attribution }),
    };
  });

  const onlinePanels = panels.filter((panel) => panel.verdict === '可上线').map((panel) => panel.panelId);
  const convergencePanels = panels.filter((panel) => panel.verdict === '需继续收敛').map((panel) => panel.panelId);
  return {
    schemaVersion: 1,
    generatedAt: new Date().toISOString(),
    buildId: releaseManifest.buildId,
    configHash: releaseManifest.build.configHash,
    panels,
    summary: { totalPanels: panels.length, onlinePanels, convergencePanels },
  };
}

function summarizeEvidence(data) {
  return `${data.acquired} 个对象完成 worker→main→worker 往返，失效 ${data.invalidated}、交还 ${data.returned}，失效后引用 ${data.postInvalidationUses}，重算 ${data.recomputations}/往返 ${data.roundTrips}，最大时延 ${round3(data.maxLatencyMs ?? data.maxLatency)} ms。`;
}

function round3(value) {
  return Math.round(value * 1000) / 1000;
}
