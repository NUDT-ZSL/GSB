/**
 * 内部声明策略的浏览器无关部分。
 * 名称清单只在构建期（Node 侧）注入，浏览器产物不携带任何内部名称字面量，
 * 从机制上保证对外托管产物中名称清单“不可取得”（要求 3）。
 */

const GLOBAL_KEY = '__WB_INTERNAL_NAME_LIST__';

interface PolicyGlobal {
  [GLOBAL_KEY]?: readonly string[];
}

function policyGlobal(): PolicyGlobal {
  return globalThis as unknown as PolicyGlobal;
}

/** 构建期插件调用，仅供 Node/测试环境使用。 */
export function configureInternalNames(names: readonly string[]): void {
  policyGlobal()[GLOBAL_KEY] = [...names];
}

export function getInternalNames(): readonly string[] {
  return policyGlobal()[GLOBAL_KEY] ?? [];
}
