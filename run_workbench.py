#!/usr/bin/env python3
"""离线选矿分选工作台入口。

运行步骤：
  1. 固定种子生成颗粒样本 CSV（含坏数据行）与代价矩阵配置；
  2. 基线流水线 -> outputs/base；
  3. 同批样本再跑一次 -> outputs/determinism_check，逐文件核对可复现性；
  4. 追加同口径新样本后重跑 -> outputs/rerun_append，与基线结果比对。

用法：
  python3 run_workbench.py
"""

import filecmp
import os
import json

from ore_sorting import config
from ore_sorting.pipeline import run_pipeline
from ore_sorting.samples import (
    generate_particles,
    write_cost_config,
    write_sample_csv,
)
from ore_sorting.table import write_json

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")
OUT_DIR = os.path.join(ROOT, "outputs")
SAMPLE_CSV = os.path.join(DATA_DIR, "particles.csv")
APPEND_CSV = os.path.join(DATA_DIR, "particles_appended.csv")

# 可复现性比对时忽略的非确定性/二进制文件
COMPARE_SKIP = {"model_bundle.pkl"}


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    cost_matrix = config.default_cost_matrix()

    # 1) 固定种子样本 + 代价配置
    rows, _, _ = generate_particles(seed=config.SEED)
    write_sample_csv(SAMPLE_CSV, rows)
    write_cost_config(os.path.join(DATA_DIR, "cost_matrix.json"), cost_matrix)
    print(f"[1/4] 已生成样本 {SAMPLE_CSV}（含坏数据行用于错误码核对）")

    # 2) 基线运行
    base = run_pipeline(SAMPLE_CSV, os.path.join(OUT_DIR, "base"),
                        cost_matrix, tag="base")
    print(f"[2/4] 基线流水线完成：优化总代价={base.summary['optimized_total_cost']:.2f}")

    # 3) 确定性重跑
    rerun = run_pipeline(
        SAMPLE_CSV, os.path.join(OUT_DIR, "determinism_check"),
        cost_matrix, tag="determinism_check"
    )
    determinism = compare_dirs(
        os.path.join(OUT_DIR, "base"),
        os.path.join(OUT_DIR, "determinism_check"),
    )
    write_json(os.path.join(OUT_DIR, "determinism_check", "file_diff.json"),
               determinism)
    print(f"[3/4] 确定性重跑：文本产物一致={determinism['all_text_equal']}")

    # 4) 追加样本同口径重跑
    append_rows, _, _ = generate_particles(
        n_per_class=(60, 40, 30), seed=config.SEED + 777, n_bad=0
    )
    # 追加样本 ID 加前缀避免与基线重复
    for row in append_rows:
        row[config.ID_COL] = "A" + row[config.ID_COL]
    write_sample_csv(APPEND_CSV, rows + append_rows)
    appended = run_pipeline(
        APPEND_CSV, os.path.join(OUT_DIR, "rerun_append"),
        cost_matrix, tag="rerun_append"
    )
    comparison = compare_summaries(base.summary, appended.summary)
    write_json(os.path.join(OUT_DIR, "rerun_append", "baseline_comparison.json"),
               comparison)
    print(f"[4/4] 追加样本重跑：样本 {comparison['n_clean_samples_base']} -> "
          f"{comparison['n_clean_samples_append']}，检验仍全部通过="
          f"{comparison['all_checks_still_pass']}")

    write_json(os.path.join(OUT_DIR, "run_report.json"), {
        "base": base.summary,
        "determinism": determinism,
        "append_comparison": comparison,
        "error_codes_base": base.error_log.codes(),
        "error_codes_determinism": rerun.error_log.codes(),
        "error_codes_append": appended.error_log.codes(),
    })
    print("全部产物已写入 outputs/，业务错误码见各目录 error_codes.json")


def compare_dirs(dir_a, dir_b):
    diffs = []
    names = sorted(
        n for n in os.listdir(dir_a)
        if n in os.listdir(dir_b) and n not in COMPARE_SKIP
    )
    for name in names:
        path_a = os.path.join(dir_a, name)
        path_b = os.path.join(dir_b, name)
        if not os.path.isfile(path_a):
            continue
        if name.endswith(".json"):
            # JSON 比对忽略运行标签 tag，其余内容必须完全一致
            obj_a = json.load(open(path_a, encoding="utf-8"))
            obj_b = json.load(open(path_b, encoding="utf-8"))
            obj_a.pop("tag", None)
            obj_b.pop("tag", None)
            equal = obj_a == obj_b
        else:
            equal = filecmp.cmp(path_a, path_b, shallow=False)
        if not equal:
            diffs.append(name)
    return {
        "compared_files": names,
        "different_files": diffs,
        "all_text_equal": len(diffs) == 0,
    }


def compare_summaries(base, appended):
    checks = [
        base["audit_consistent"],
        base["scenario_surge_passed"],
        base["scenario_reversal_passed"],
        appended["audit_consistent"],
        appended["scenario_surge_passed"],
        appended["scenario_reversal_passed"],
    ]
    return {
        "n_clean_samples_base": base["n_clean_samples"],
        "n_clean_samples_append": appended["n_clean_samples"],
        "threshold_deltas_base": base["threshold_deltas"],
        "threshold_deltas_append": appended["threshold_deltas"],
        "optimized_cost_base": base["optimized_total_cost"],
        "optimized_cost_append": appended["optimized_total_cost"],
        "all_checks_still_pass": all(checks),
    }


if __name__ == "__main__":
    main()
