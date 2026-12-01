"""控制台与回看报告（不依赖第三方表格库）。"""

import numpy as np

from .generate import GRADE_NAMES


def print_pool_overview(pool: dict, config) -> None:
    samples = pool["samples"]
    point_counts = np.array([s.n_raw_points for s in samples.values()])
    grade_counter = {name: 0 for name in GRADE_NAMES}
    for grade in pool["labeled_ratings"].values():
        grade_counter[GRADE_NAMES[grade]] += 1
    for grade in pool["heldout_ratings"].values():
        grade_counter[GRADE_NAMES[grade]] += 1
    queryable = sum(1 for s in samples.values() if s.queryable)
    print("=" * 64)
    print("样本池概览（固定种子载入）")
    print("=" * 64)
    print(f"总批次数            : {len(samples)}")
    print(f"初始已评定训练批次  : {len(pool['labeled_ids'])}")
    print(f"固定预留留出批次    : {len(pool['heldout_ids'])}")
    print(f"未标注候选批次      : {len(pool['candidate_ids'])}")
    print(f"可查询/不可查询候选 : {queryable}/{len(samples) - queryable}")
    print("各品质等级计数（已评定+留出）: "
          + "，".join(f"{k} {v}" for k, v in grade_counter.items()))
    print(f"曲线原始采样点数    : min={point_counts.min()} "
          f"max={point_counts.max()} mean={point_counts.mean():.1f}")
    print(f"等间隔重采样点数    : {config.n_resample_points}")


def print_round(round_record: dict) -> None:
    r = round_record
    print("\n" + "-" * 64)
    print(f"第 {r['round']} 轮送检清单（预算名额后剩余 "
          f"{r['remaining_budget_after']}）")
    print("-" * 64)
    header = (f"{'批次':<8}{'综合分数':>10}{'熵分量':>10}"
              f"{'分歧分量':>10}{'惩罚':>10}{'揭示等级':>8}")
    print(header)
    for item in r["selection"]:
        print(f"{item['batch_id']:<8}{item['composite_score']:>10.4f}"
              f"{item['entropy_component']:>10.4f}"
              f"{item['disagreement_component']:>10.4f}"
              f"{item['penalty']:>10.4f}{item['revealed_grade']:>8}")
    reduction = r["uncertainty_reduction"]
    reduction_text = "—（首轮基线）" if reduction is None else f"{reduction:+.2%}"
    print(f"不确定性剩余量(候选均分): {r['uncertainty_total']:.4f} "
          f"| 缩减比例: {reduction_text}")
    flags = []
    if r["negative_reduction"]:
        flags.append("缩减为负")
    if r["no_substantive_drop"]:
        flags.append("无实质下降")
    if r["stagnation"]:
        flags.append("采集停滞")
    if flags:
        print("停滞标记: " + "、".join(flags) + "（不再静默消耗预算）")
    print(f"本轮留出准确率: {r['heldout_accuracy']:.4f}")
    if r["downweights"]:
        print("降权记录:")
        for dw in r["downweights"]:
            refs = ", ".join(
                f"{x['reference_batch']}(d={x['distance']:.3f},"
                f"-{x['contribution']:.4f})" for x in dw["references"])
            print(f"  {dw['batch_id']} 总降权 {dw['penalty']:.4f} "
                  f"群{dw['group_id']} 参照: {refs}")
    if r["non_queryable"]:
        print("不可查询批次（不参与排序）: "
              + ", ".join(x["batch_id"] for x in r["non_queryable"]))


def print_summary(summary: dict) -> None:
    print("\n" + "=" * 64)
    print("选样结束摘要")
    print("=" * 64)
    print(f"停止轮次  : {summary['stop_round']}")
    print(f"停止原因  : {summary['stop_reason']}")
    print(f"末轮留出准确率: {summary['final_heldout_accuracy']}")
    print("逐轮准确率曲线: "
          + " -> ".join(f"{v:.4f}" for v in summary["accuracy_curve"]))
    print("逐轮不确定性剩余量: "
          + " -> ".join(f"{v:.4f}" for v in summary["uncertainty_curve"]))
    reductions = [v for v in summary["uncertainty_reduction_curve"]
                  if v is not None]
    if reductions:
        print("逐轮缩减比例: —（首轮） -> "
              + " -> ".join(f"{v:+.2%}" for v in reductions))


def inspect_round(state: dict, round_no: int, batch_id: str | None) -> None:
    rounds = state["rounds"]
    if not 1 <= round_no <= len(rounds):
        raise ValueError(f"轮次号超出范围，已有 {len(rounds)} 轮记录")
    record = rounds[round_no - 1]
    if batch_id is None:
        print_round(record)
        return

    selected = {x["batch_id"]: x for x in record["selection"]}
    if batch_id in selected:
        item = selected[batch_id]
        print(f"批次 {batch_id} 在第 {round_no} 轮入选：")
        print(f"  综合分数={item['composite_score']:.6f} "
              f"熵={item['entropy_component']:.6f} "
              f"分歧={item['disagreement_component']:.6f} "
              f"惩罚={item['penalty']:.6f} 揭示等级={item['revealed_grade']}")
        return

    for dw in record["downweights"]:
        if dw["batch_id"] == batch_id:
            print(f"批次 {batch_id} 在第 {round_no} 轮被降权：")
            print(f"  总降权幅度={dw['penalty']:.6f} 所属群={dw['group_id']}")
            for ref in dw["references"]:
                print(f"  参照批次 {ref['reference_batch']}: "
                      f"距离={ref['distance']:.6f} "
                      f"参照历史分={ref['reference_score']:.6f} "
                      f"贡献降权={ref['contribution']:.6f}")
            return

    for entry in record["scoring"]:
        if entry["batch_id"] == batch_id:
            print(f"批次 {batch_id} 在第 {round_no} 轮参与排序但未入选：")
            print(f"  原始分={entry['raw_score']:.6f} "
                  f"惩罚后分={entry['penalized_score']:.6f} "
                  f"熵={entry['entropy_component']:.6f} "
                  f"分歧={entry['disagreement_component']:.6f}")
            print("  预测概率=" + ", ".join(
                f"{GRADE_NAMES[i]}:{p}" for i, p in
                enumerate(entry["probabilities"])))
            return
    print(f"第 {round_no} 轮记录中未找到批次 {batch_id}（可能已在前序轮次入选）")
