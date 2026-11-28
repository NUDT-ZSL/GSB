#!/usr/bin/env python3
"""
航天任务演示序列确定性多帧融合内核——一键演示入口。

运行：python3 run_demo.py
仅依赖 NumPy 与标准库；所有产物写入工作目录下的 runs/。
覆盖业务要求 1-8：
  1 清晰度图/分区掩码/划分依据   2 曝光判定与分区衰减权重/标记图
  3 归一化加权融合与贡献摘要     4 解析真值核验与不达标清单
  5 参数变更增量重算 vs 全量     6 独立权重推导逐像素核对
  7 中断续算一致性               8 整体趋势摘要与最差帧
"""

import json
import os
import shutil

import numpy as np

from spacefusion.config import DEFAULT_CONFIG
from spacefusion.pipeline import (
    affected_frames,
    compare_workdirs,
    prepare_dataset,
    resume_stats,
    run_full,
    run_incremental,
)
from spacefusion.store import (
    dataset_fingerprint,
    write_json,
)


ROOT = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(ROOT, "runs")


def _banner(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def _summary_line(result: dict) -> None:
    trend = result["trend"]
    print(f"  指纹 {result['fingerprint']} | 帧数 {trend['n_frames']} "
          f"| 通过率 {trend['pass_rate']:.1%} "
          f"| 不达标 {trend['n_failed']} 帧")
    wf = trend["worst_frames"]
    print(f"  最差帧 -> 背景清晰度 {wf['background_sharpness']['frame']} / "
          f"边缘锐度 {wf['edge_sharpness_ratio']['frame']} / "
          f"光晕亮度 {wf['halo_brightness']['frame']} / "
          f"光晕面积 {wf['halo_bad_area']['frame']}")


def main() -> None:
    if os.path.exists(RUNS):
        shutil.rmtree(RUNS)
    os.makedirs(RUNS, exist_ok=True)
    cfg = DEFAULT_CONFIG
    fp = dataset_fingerprint(cfg)

    # ---- 场景 A：全量重算（要求 1/2/3/4/6/8）----
    _banner("场景 A：确定性样本生成 + 全量融合流水线")
    work_full = os.path.join(RUNS, "full")
    prepare_dataset(work_full, cfg)
    full = run_full(work_full, cfg, reset=True, fingerprint=fp)
    _summary_line(full)
    audits = full["weight_audits"]
    total_checked = sum(a["pixels_checked"] for a in audits)
    total_mismatch = sum(a["mismatch_pixels"] for a in audits)
    print(f"  独立权重核对：核对像素 {total_checked}，"
          f"超容差像素 {total_mismatch}，"
          f"容差 {cfg.weight_tol:g}")

    # ---- 场景 B：参数变更增量重算（要求 5）----
    _banner("场景 B：曝光参数变更，仅重算受影响帧并与全量比对")
    changed_gains = {4: 0.55, 5: 1.5}
    affected = affected_frames(cfg, cfg, gain_overrides=changed_gains)
    print(f"  变更帧 {sorted(changed_gains)} -> 受影响帧 {affected}")

    # 增量目录：先在基线上完成全量（建立缓存），再仅失效受影响帧重算
    work_inc = os.path.join(RUNS, "incremental")
    prepare_dataset(work_inc, cfg)
    run_full(work_inc, cfg, reset=True, fingerprint=fp)
    prepare_dataset(work_inc, cfg, gain_overrides=changed_gains)
    inc = run_incremental(work_inc, cfg, affected,
                          gain_overrides=changed_gains)

    # 对照：相同参数变更下的独立全量重算目录（从零计算，无缓存可复用）
    work_ref = os.path.join(RUNS, "full_recompute")
    fp_ref = prepare_dataset(work_ref, cfg,
                             gain_overrides=changed_gains)
    recompute = run_full(work_ref, cfg, reset=True,
                         fingerprint=fp_ref,
                         gain_overrides=changed_gains)
    # 增量与全量现在使用同一数据集指纹，输出目录可直接逐像素比对
    consistency = compare_workdirs(
        work_inc, work_ref, fp_ref, fp_ref, cfg)
    print(f"  增量重算帧 {inc['recomputed_frames']}")
    print(f"  复用未受影响帧（阶段一）"
          f"{len(inc.get('reused_stage1_frames', []))} 个，"
          f"实际重算 {len(inc['recomputed_frames'])} 个")
    print(f"  一致性：首个分歧帧 {consistency['first_divergent_frame']}，"
          f"分歧像素 {consistency['total_divergent_pixels']}，"
          f"逐像素一致={consistency['identical']}")
    write_json(os.path.join(RUNS, "incremental_consistency.json"),
               consistency)

    # ---- 场景 C：中断续算（要求 7）----
    _banner("场景 C：帧序列中断后从检查点续算")
    work_resume = os.path.join(RUNS, "resume")
    prepare_dataset(work_resume, cfg)
    interrupted = run_full(work_resume, cfg, reset=True,
                           stop_after_stage1=5, fingerprint=fp)
    stats_before = resume_stats(work_resume, fp)
    print(f"  中断时已完成阶段一 {stats_before['stage1_completed']} 帧，"
          f"续算起点帧 {stats_before['resume_from_frame']}")
    resumed = run_full(work_resume, cfg, reset=False, fingerprint=fp)
    stats_after = resume_stats(work_resume, fp)
    print(f"  续算后阶段一完成 {stats_after['stage1_completed']} / "
          f"{cfg.n_frames}，融合完成 {stats_after['fusion_completed']} / "
          f"{cfg.n_frames}")

    work_resume_ref = os.path.join(RUNS, "resume_full_ref")
    prepare_dataset(work_resume_ref, cfg)
    run_full(work_resume_ref, cfg, reset=True, fingerprint=fp)
    resume_consistency = compare_workdirs(
        work_resume, work_resume_ref, fp, fp, cfg)
    print(f"  续算 vs 不中断全量：首个分歧帧 "
          f"{resume_consistency['first_divergent_frame']}，"
          f"分歧像素 {resume_consistency['total_divergent_pixels']}，"
          f"逐像素一致={resume_consistency['identical']}")
    write_json(os.path.join(RUNS, "resume_consistency.json"),
               resume_consistency)

    # ---- 汇总报告落盘 ----
    summary = {
        "config": cfg.to_dict(),
        "baseline_fingerprint": fp,
        "changed_fingerprint": fp_ref,
        "weight_audit": {
            "pixels_checked": total_checked,
            "mismatch_pixels": total_mismatch,
            "tolerance": cfg.weight_tol,
            "passed": total_mismatch == 0,
        },
        "incremental": {
            "changed_gains": changed_gains,
            "affected_frames": affected,
            "consistency": consistency,
        },
        "resume": {
            "stats_before_interrupt": stats_before,
            "stats_after_resume": stats_after,
            "consistency": resume_consistency,
        },
        "trend": full["trend"],
    }
    write_json(os.path.join(RUNS, "demo_summary.json"), summary)
    _banner("演示完成")
    print(f"  全部产物目录：{RUNS}")
    print("  - frames/ 确定性样本与解析真值；derived/ 清晰度/权重缓存；")
    print("  - fused/ 融合帧(npy+ppm)与贡献摘要；reports/ 核验与权重明细；")
    print("  - checkpoints/ 中断检查点；demo_summary.json 总报告。")


if __name__ == "__main__":
    main()
