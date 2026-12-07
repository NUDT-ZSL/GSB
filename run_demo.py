"""离线主题覆盖推荐流水线演示入口。

用法::

    PYTHONPATH=src python3 run_demo.py

固定种子重新生成 data/ 下的目录、需求样本、基础分与约束配置，
对全部服务点样本执行召回-重排-覆盖归因，并写入 data/coverage.db。
"""

from __future__ import annotations

import json
from pathlib import Path

from recsys.coverage import CAUSE_LABELS
from recsys.data_gen import FIXED_SEED
from recsys.pipeline import run_pipeline


def main() -> None:
    workspace = Path(__file__).resolve().parent
    data_dir = workspace / "data"
    db_path = data_dir / "coverage.db"

    dataset, results, store = run_pipeline(
        data_dir=data_dir,
        db_path=db_path,
        regenerate=True,
        seed=FIXED_SEED,
    )

    print(f"固定种子 {FIXED_SEED} 生成资源 {len(dataset.resources)} 条，"
          f"其中冷启动 {sum(r.is_cold_start for r in dataset.resources)} 条")
    print(f"SQLite 覆盖记录库：{db_path}")

    for result in results:
        demand = result.demand
        print("\n" + "=" * 72)
        print(f"服务点 {demand.site_id}（批次 {result.site_batch_no}）")
        print(f"需求文本：{demand.raw_text}")
        print(f"归一主题：{', '.join(demand.themes)}")
        print(f"服务对象：{', '.join(demand.beneficiary_categories)}")
        print(f"召回候选：{len(result.candidates)} 个；推荐列表 top{len(result.ranked)}：")
        for item in result.ranked:
            print(
                f"  #{item.rank} {item.resource_id}  基础分={item.base_score:<7} "
                f"冷启加分={item.coldstart_bonus:<6} 边际增益={item.marginal_gain:<6} "
                f"联合分={item.final_score:<7} 新覆盖={item.newly_covered_themes or '-'} "
                f"召回路={','.join(item.routes)}"
            )

        print("主题覆盖清单：")
        for coverage in result.report.coverage:
            status = "已覆盖" if coverage.covered else "零覆盖"
            detail = (
                f"资源={coverage.resource_ids} 位次={coverage.ranks}"
                if coverage.covered
                else "无资源进入推荐列表"
            )
            print(f"  - {coverage.theme}: {status}，{detail}")

        if result.report.gaps:
            print("缺口归因与补足方向：")
            for gap in result.report.gaps:
                print(
                    f"  - {gap.theme}: {CAUSE_LABELS[gap.cause]} "
                    f"(满足硬约束匹配数={gap.eligible_match_count}, "
                    f"被硬约束拦截={gap.out_of_constraint_count}, "
                    f"最高基础分={gap.max_base_score}, 最高分资源={gap.top_resource_id})"
                )
                print(f"      建议：{gap.suggestion}")
        else:
            print("缺口归因：全部需求主题均已覆盖")

    # 演示按主题回看历次批次
    print("\n" + "=" * 72)
    print("按主题回看 legal_aid 的历次批次覆盖记录：")
    print(json.dumps(store.theme_history("legal_aid"), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
