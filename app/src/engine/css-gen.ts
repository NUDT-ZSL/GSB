import { flatten } from './traverse';
import type { AttributionEntry, Fragment, TrackedProp, ViewId } from './types';

/**
 * 把归属结论外化为“固定取值工具类外部样式表 + 元素类名”。
 * 每个受管属性对应一组有限取值类（如 .wb-fs-15px），样式表规则数只与
 * 语料中出现的“不同取值个数”相关，而与元素数解耦；基准与三倍规模共享
 * 同一取值空间，样式表字节保持稳定。元素只写 class、不写内联 style，
 * 三处视图命中同一规则 -> 跨视图零翻转（要求 2、6）。
 */

const CSS_PROP_NAME: Record<TrackedProp, string> = {
  fontSize: 'font-size',
  lineHeight: 'line-height',
  color: 'color',
  paddingLeft: 'padding-left',
};

const CLASS_PREFIX: Record<TrackedProp, string> = {
  fontSize: 'wb-fs',
  lineHeight: 'wb-lh',
  color: 'wb-cl',
  paddingLeft: 'wb-pl',
};

export interface ElementStyleValue {
  elementId: string;
  /** 元素应附加的工具类名（按受管属性）。 */
  classes: Partial<Record<TrackedProp, string>>;
}

export interface GeneratedStylesheet {
  css: string;
  coveredElementIds: string[];
  elementValues: ElementStyleValue[];
  /** 取值 -> 类名，供渲染器与测试复用。 */
  valueToClass: Record<TrackedProp, Map<string, string>>;
}

function classNameFor(prop: TrackedProp, value: string): string {
  const safe = value.replace(/[^a-zA-Z0-9]+/g, '-').replace(/^-|-$/g, '').toLowerCase();
  return `${CLASS_PREFIX[prop]}-${safe}`;
}

export function generateStylesheet(
  fragments: Fragment[],
  byView: Record<ViewId, Map<string, AttributionEntry[]>>,
): GeneratedStylesheet {
  const flat = flatten(fragments);
  const coveredElementIds: string[] = [];
  const elementValues: ElementStyleValue[] = [];
  const distinctValues: Record<TrackedProp, Set<string>> = {
    fontSize: new Set(),
    lineHeight: new Set(),
    color: new Set(),
    paddingLeft: new Set(),
  };

  for (const item of flat) {
    if (item.node.tag === '#text') {
      continue;
    }
    const entries = byView['article']!.get(item.node.id)!;
    const classes: Partial<Record<TrackedProp, string>> = {};
    for (const entry of entries) {
      // 内部 var() 已在规范化阶段剥离，这里再做一次防御。
      if (entry.effectiveValue.includes('var(--wb-')) {
        continue;
      }
      distinctValues[entry.prop].add(entry.effectiveValue);
      classes[entry.prop] = classNameFor(entry.prop, entry.effectiveValue);
    }
    coveredElementIds.push(item.node.id);
    elementValues.push({ elementId: item.node.id, classes });
  }

  const valueToClass = {} as Record<TrackedProp, Map<string, string>>;
  const rules: string[] = [];
  for (const prop of Object.keys(CSS_PROP_NAME) as TrackedProp[]) {
    valueToClass[prop] = new Map();
    for (const value of [...distinctValues[prop]].sort()) {
      const className = classNameFor(prop, value);
      valueToClass[prop].set(value, className);
      rules.push(`.${className}{${CSS_PROP_NAME[prop]}:${value}}`);
    }
  }

  return {
    css: `${rules.join('\n')}\n`,
    coveredElementIds,
    elementValues,
    valueToClass,
  };
}
