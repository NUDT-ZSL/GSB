export type Expectation = 'pass' | 'reject';

export interface Fragment {
  id: string;
  /** 期望裁定：pass=合法片段，reject=含违规取值的可疑片段。 */
  expectation: Expectation;
  /** 违规类别标签，用于核对退回理由是否与触发点一一对应。 */
  threat: string;
  html: string;
}

export interface Corpus {
  generatedAt: string;
  baseCount: number;
  fragments: Fragment[];
}
