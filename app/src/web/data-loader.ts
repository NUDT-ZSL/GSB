import type { AttributionReport, Fragment } from '../engine/types';
import type { ElementStyleValue } from '../engine/css-gen';

export interface BrowserPipeline {
  corpusId: string;
  mode: string;
  fragments: Fragment[];
  report: AttributionReport;
  css: string;
  elementValues: ElementStyleValue[];
}

/** 运行时加载独立语料资产；相对路径适配静态托管子目录部署。 */
export async function loadPipelineData(): Promise<BrowserPipeline> {
  const response = await fetch(
    new URL(
      /* @vite-ignore */ '../workbook-data.json',
      import.meta.url,
    ),
  );
  if (!response.ok) {
    throw new Error(`workbook data load failed: ${response.status}`);
  }
  return (await response.json()) as BrowserPipeline;
}
