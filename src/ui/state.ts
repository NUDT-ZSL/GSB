import type { LoadedCorpus, VerdictReport } from '../cnote/types';

export interface AppState {
  corpus: LoadedCorpus;
  report: VerdictReport;
}
