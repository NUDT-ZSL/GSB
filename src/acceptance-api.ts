import { collectFidelity } from './cnote/fidelity';
import { referenceStabilitySeries, runRoundTripDom } from './cnote/codec';
import type { AppState } from './ui/state';

export interface AcceptanceApi {
  runId: string;
  ping: () => string;
  getBuildMeta: () => typeof __BUILD_META__;
  getCorpusInfo: () => {
    name: string;
    url: string;
    sha256: string;
    count: number;
    edits: number;
  };
  getVerdictReport: () => AppState['report'];
  fidelityProbe: () => Promise<Awaited<ReturnType<typeof collectFidelity>>>;
  roundTripProbe: () => Promise<Array<{
    id: string;
    driftRounds: number;
    maxGrowthPct: number;
    samples: unknown;
  }>>;
  referenceProbe: () => Array<{ id: string; series: number[]; maxGrowthPct: number }>;
}

export function installAcceptanceApi(state: AppState): AcceptanceApi {
  const runId = `chromium-${Date.now().toString(16)}-${Math.random().toString(36).slice(2, 8)}`;
  const probeHost = document.createElement('div');
  probeHost.dataset.testid = 'acceptance-roundtrip-host';
  probeHost.style.cssText = 'position:fixed;left:-10000px;top:0;width:1000px;';
  document.body.appendChild(probeHost);

  const api: AcceptanceApi = {
    runId,
    ping: () => 'pong',
    getBuildMeta: () => __BUILD_META__,
    getCorpusInfo: () => ({
      name: state.corpus.sourceName,
      url: state.corpus.sourceUrl,
      sha256: state.corpus.sha256,
      count: state.corpus.fragments.length,
      edits: state.corpus.edits.length,
    }),
    getVerdictReport: () => state.report,
    fidelityProbe: () => collectFidelity(state),
    async roundTripProbe() {
      const results = [];
      const fragments = state.corpus.fragments;
      for (let index = 0; index < fragments.length; index += 1) {
        const fragment = fragments[index];
        const result = runRoundTripDom(fragment, state.corpus, probeHost, 3);
        results.push({
          id: fragment.id,
          driftRounds: result.driftRounds,
          maxGrowthPct: result.maxGrowthPct,
          samples: result.samples,
        });
        if (index % 40 === 39) await new Promise((resolve) => setTimeout(resolve, 0));
      }
      return results;
    },
    referenceProbe() {
      return state.corpus.fragments.map((fragment) => {
        const series = referenceStabilitySeries(fragment, 6);
        const baseline = series[0];
        const maxGrowthPct = Math.max(...series.map((bytes) => Math.abs(((bytes - baseline) / baseline) * 100)));
        return { id: fragment.id, series, maxGrowthPct: Number(maxGrowthPct.toFixed(4)) };
      });
    },
  };

  window.__CNOTE_ACCEPTANCE__ = api as unknown as Window['__CNOTE_ACCEPTANCE__'];
  return api;
}
