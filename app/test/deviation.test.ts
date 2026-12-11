import { describe, expect, it } from 'vitest';
import {
  inactiveConditionFixture,
  orderDependencyFixture,
  sourceOverreachFixture,
} from '../src/corpus/deviation-fixtures';
import { attributeFragments } from '../src/engine/attribution';
import type { DeviationCategory } from '../src/engine/types';

function categoriesOf(fragment: ReturnType<typeof inactiveConditionFixture>): DeviationCategory[] {
  const { report } = attributeFragments([fragment], 'deviation');
  return [...new Set(report.deviations.map((deviation) => deviation.category))];
}

describe('要求 7：偏差三分类', () => {
  it('来源越界归入 source-overreach 并指明视图', () => {
    const { report } = attributeFragments([sourceOverreachFixture()], 'deviation');
    const deviation = report.deviations.find(
      (candidate) => candidate.category === 'source-overreach',
    );
    expect(deviation).toBeDefined();
    expect(deviation!.views).toContain('article');
    expect(deviation!.reason).toContain('越界');
  });

  it('声明顺序依赖归入 declaration-order-dependency', () => {
    expect(categoriesOf(orderDependencyFixture())).toContain(
      'declaration-order-dependency',
    );
  });

  it('条件类名未生效归入 conditional-class-inactive', () => {
    expect(categoriesOf(inactiveConditionFixture())).toContain(
      'conditional-class-inactive',
    );
  });

  it('每条偏差都带元素、属性、期望与实际依据', () => {
    const { report } = attributeFragments(
      [sourceOverreachFixture(), orderDependencyFixture(), inactiveConditionFixture()],
      'deviation',
    );
    expect(report.deviations.length).toBeGreaterThanOrEqual(3);
    for (const deviation of report.deviations) {
      expect(deviation.elementId).toBeTruthy();
      expect(deviation.prop).toBeTruthy();
      expect(deviation.views.length).toBeGreaterThan(0);
      expect(deviation.expected.source).toBeTruthy();
      expect(deviation.actual.source).toBeTruthy();
    }
  });
});
