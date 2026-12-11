import type {
  AttributionDeviation,
  AttributionReport,
  DeviationCategory,
  Fragment,
  TrackedProp,
  ViewId,
} from '../engine/types';

/** 要求 7：逐元素归属偏差类别与依据的编辑端可视化。 */

interface BrowserPipeline {
  corpusId: string;
  mode: string;
  fragments: Fragment[];
  report: AttributionReport;
}

const CATEGORY_LABEL: Record<DeviationCategory, string> = {
  'source-overreach': '来源越界',
  'declaration-order-dependency': '声明顺序依赖',
  'conditional-class-inactive': '条件类名未生效',
};

const PROP_LABEL: Record<TrackedProp, string> = {
  fontSize: '字号',
  lineHeight: '行距',
  color: '颜色',
  paddingLeft: '缩进',
};

const VIEW_LABEL: Record<ViewId, string> = {
  catalog: '目录页',
  article: '正文页',
  formula: '公式块展开区',
};

export function mountInspectionPanel(pipeline: BrowserPipeline, view: ViewId): void {
  const panel = document.createElement('aside');
  panel.setAttribute('data-wb-inspector', '');

  const heading = document.createElement('h2');
  heading.textContent = `逐元素归属（${VIEW_LABEL[view]}）`;
  panel.appendChild(heading);

  const meta = document.createElement('p');
  meta.textContent =
    `语料 ${pipeline.corpusId}｜元素 ${pipeline.report.stats.elementCount} 个｜` +
    `跨视图翻转 ${pipeline.report.stats.crossViewFlipElements} 个｜` +
    `来源不一致 ${pipeline.report.stats.mismatchedElements} 个`;
  panel.appendChild(meta);

  const deviationHeading = document.createElement('h3');
  deviationHeading.textContent = '偏差依据（可向例题作者逐条说明）';
  panel.appendChild(deviationHeading);

  const list = document.createElement('ul');
  const relevant = pipeline.report.deviations.filter((deviation) =>
    deviation.views.includes(view),
  );
  if (relevant.length === 0) {
    const empty = document.createElement('li');
    empty.textContent = '当前视图无偏差。';
    list.appendChild(empty);
  }
  for (const deviation of relevant) {
    list.appendChild(renderDeviation(deviation));
  }
  panel.appendChild(list);

  document.body.appendChild(panel);
}

function renderDeviation(deviation: AttributionDeviation): HTMLElement {
  const item = document.createElement('li');
  item.setAttribute('data-deviation-category', deviation.category);
  const views = deviation.views.map((view) => VIEW_LABEL[view]).join('、');
  item.textContent =
    `元素 ${deviation.elementId}｜${PROP_LABEL[deviation.prop]}｜` +
    `类别：${CATEGORY_LABEL[deviation.category]}｜涉及视图：${views}｜` +
    `期望 ${deviation.expected.source}${deviation.expected.value ? `=${deviation.expected.value}` : ''}，` +
    `实际 ${deviation.actual.source}=${deviation.actual.value}｜依据：${deviation.reason}`;
  return item;
}
