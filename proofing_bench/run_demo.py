"""醒发判级工作台端到端演示与验收脚本。

直接运行::

    python run_demo.py --out-dir artifacts/run

覆盖三项验收：

1. 用含已知阶段标注的成对样本核对判级混淆与权重记录；
2. 构造温度先升而纹理未起的矛盾批次，检查一致性得分下降、
   进入复核清单且归因指向温度通道；
3. 以独立参考模块重算模板距离与聚类指派，比对分歧标记。
"""

import argparse
import hashlib
import os
import tempfile

import numpy as np

from proofing_bench import config as cfg
from proofing_bench.generator import generate_dataset
from proofing_bench.io_utils import read_bundle
from proofing_bench.pipeline import run_pipeline


def _print_header(title):
    print("\n" + "=" * 68)
    print(title)
    print("=" * 68)


def check_grading_and_weights(report):
    """验收 1：判级混淆与权重记录核对。"""
    _print_header("验收 1｜已知阶段标注下的判级混淆与权重记录")
    normal = [
        row for row in report["batch_reports"]
        if not row["contradiction"]
        and row["alignable"]
        and not row["texture_channel_missing"]
        and not row["thermal_channel_missing"]
    ]
    correct = sum(
        row["true_stage"] == row["predicted_stage"] for row in normal
    )
    print(f"正常可对齐批次判级准确率: {correct}/{len(normal)}")
    print("混淆矩阵（行=真实阶段，列=判级阶段）:")
    header = "真实阶段\\判级".ljust(16) + "".join(
        stage.ljust(16) for stage in cfg.STAGES
    )
    print(header)
    for stage in cfg.STAGES:
        row = report["confusion_matrix"][stage]
        print(
            stage.ljust(16)
            + "".join(str(row[other]).ljust(16) for other in cfg.STAGES)
        )

    sample = report["fusion_ledger"][0]
    print("\n融合权重台账（示例批次）:")
    print(f"  batch_id={sample['batch_id']}")
    print(f"  纹理可靠度={sample['texture_reliability']:.4f} "
          f"权重={sample['texture_weight']:.4f}")
    print(f"  温度可靠度={sample['thermal_reliability']:.4f} "
          f"权重={sample['thermal_weight']:.4f}")
    weight_sum = sample["texture_weight"] + sample["thermal_weight"]
    print(f"  两路权重之和={weight_sum:.4f}（归一化校验）")
    return correct == len(normal) and abs(weight_sum - 1.0) < 1e-9


def check_contradiction_batches(report):
    """验收 2：温度先升、纹理未起矛盾批次的一致性与归因。"""
    _print_header("验收 2｜温度先升而纹理未起的矛盾批次")
    contradiction_ids = [
        row["batch_id"] for row in report["batch_reports"]
        if row["contradiction"]
    ]
    normal_scores = [
        row["consistency_score"]
        for row in report["batch_reports"]
        if not row["contradiction"]
        and row["alignable"]
        and not row["texture_channel_missing"]
        and not row["thermal_channel_missing"]
    ]
    review_ids = [entry["batch_id"] for entry in report["review_list"]]

    print(f"构造的矛盾批次: {contradiction_ids}")
    print(f"正常批次一致性中位数: {np.median(normal_scores):.3f}")
    all_pass = True
    for entry in report["review_list"]:
        is_contradiction = entry["batch_id"] in contradiction_ids
        print(
            f"  {entry['batch_id']} 一致性={entry['consistency_score']:.3f} "
            f"归因通道={entry['conflict_view']} "
            f"纹理判断={entry['texture_preferred_stage']} "
            f"温度判断={entry['thermal_preferred_stage']}"
        )
        if is_contradiction:
            score_drop = (
                entry["consistency_score"] < np.median(normal_scores)
            )
            in_review = entry["batch_id"] in review_ids
            thermal_attribution = entry["conflict_view"] == "thermal"
            all_pass &= score_drop and in_review and thermal_attribution
    all_contradictions_reviewed = all(
        batch_id in review_ids for batch_id in contradiction_ids
    )
    print(f"全部矛盾批次进入复核清单: {all_contradictions_reviewed}")
    print(f"复核清单按一致性升序: "
          f"{[entry['consistency_score'] for entry in report['review_list']]}")
    return all_pass and all_contradictions_reviewed


def check_reference_cross_check(report):
    """验收 3：独立参考模块重算比对。"""
    _print_header("验收 3｜独立参考模块重算比对")
    result = report["reference_cross_check"]
    print(f"参考模块总体判定通过: {result['verdict_pass']}")
    print(f"模板距离偏差: max={result['distance_deviation']['max']:.2e} "
          f"mean={result['distance_deviation']['mean']:.2e} "
          f"(容差 {result['distance_deviation']['tolerance']:.0e})")
    print(f"一致性得分偏差: max={result['consistency_deviation']['max']:.2e}")
    print(f"聚类指派表逐元素一致: {result['assignment_table_identical']}")
    print(f"分歧批次归属一致: {result['disagreement_membership_identical']}")
    print(f"复核清单成员一致且已按分数升序: "
          f"{result['review_list_identical']}")
    return result["verdict_pass"]


def check_determinism(seed=cfg.DEFAULT_SEED):
    """业务要求 7：同 seed 同参数逐字节一致。"""
    _print_header("确定性校验｜同一 seed 逐字节复现")
    first, _ = generate_dataset(seed=seed)
    second, _ = generate_dataset(seed=seed)

    def digest(batches):
        hasher = hashlib.sha256()
        for batch in batches:
            for name in sorted(batch["arrays"]):
                hasher.update(batch["arrays"][name].tobytes())
        return hasher.hexdigest()

    in_memory_match = digest(first) == digest(second)
    with tempfile.TemporaryDirectory() as dir_a, tempfile.TemporaryDirectory() as dir_b:
        generate_dataset(seed=seed, out_dir=dir_a)
        generate_dataset(seed=seed, out_dir=dir_b)
        file_names = sorted(os.listdir(os.path.join(dir_a, "dataset")))
        on_disk_match = True
        for name in file_names:
            data_a = open(os.path.join(dir_a, "dataset", name), "rb").read()
            data_b = open(os.path.join(dir_b, "dataset", name), "rb").read()
            if hashlib.sha256(data_a).digest() != hashlib.sha256(data_b).digest():
                on_disk_match = False
        arrays, meta = read_bundle(os.path.join(dir_a, "dataset", "B0000.npk"))
        embedded = (
            meta["true_stage"],
            meta["true_surface"],
            round(meta["true_texture_reliability"], 4),
            round(meta["true_thermal_reliability"], 4),
        )
    print(f"内存数组逐字节一致: {in_memory_match}")
    print(f"落盘文件逐字节一致: {on_disk_match}（{len(file_names)} 个文件）")
    print(f"内嵌真值示例 B0000: 阶段={embedded[0]} 表面={embedded[1]} "
          f"纹理可靠度={embedded[2]} 温度可靠度={embedded[3]}")
    return in_memory_match and on_disk_match


def main():
    parser = argparse.ArgumentParser(description="醒发判级工作台演示")
    parser.add_argument("--seed", type=int, default=cfg.DEFAULT_SEED)
    parser.add_argument("--out-dir", default=None,
                        help="若提供，则把数据集与报告写入该目录")
    args = parser.parse_args()

    report = run_pipeline(seed=args.seed, out_dir=args.out_dir)
    outcomes = {
        "判级与权重": check_grading_and_weights(report),
        "矛盾批次复核": check_contradiction_batches(report),
        "独立参考比对": check_reference_cross_check(report),
        "确定性复现": check_determinism(args.seed),
    }
    _print_header("验收结论")
    for name, passed in outcomes.items():
        print(f"  [{'通过' if passed else '失败'}] {name}")
    overall = all(outcomes.values())
    print(f"\n总体结论: {'全部验收通过' if overall else '存在未通过项'}")
    if args.out_dir:
        print(f"产物已写入: {os.path.abspath(args.out_dir)}")
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())
