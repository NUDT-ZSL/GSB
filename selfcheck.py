#!/usr/bin/env python3
"""
融合内核自检：以解析真值与独立权重推导为准，断言全部验收条件。

运行：python3 selfcheck.py
成功退出码 0；任一断言失败退出码 1。仅依赖 NumPy。
"""

import json
import os
import shutil
import sys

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
from spacefusion.store import dataset_fingerprint, write_json


ROOT = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(ROOT, "selfcheck_runs")


class Checker:
    def __init__(self):
        self.passed = 0
        self.failed = 0

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        if condition:
            self.passed += 1
            print(f"  [PASS] {name}")
        else:
            self.failed += 1
            print(f"  [FAIL] {name} {detail}")


def main() -> int:
    if os.path.exists(WORK):
        shutil.rmtree(WORK)
    os.makedirs(WORK, exist_ok=True)
    cfg = DEFAULT_CONFIG
    fp = dataset_fingerprint(cfg)
    ck = Checker()

    # 1-4/6/8：全量流水线
    wd = os.path.join(WORK, "full")
    prepare_dataset(wd, cfg)
    result = run_full(wd, cfg, reset=True, fingerprint=fp)
    reports = result["frame_reports"]

    ck.check("帧数完整", len(reports) == cfg.n_frames)
    ck.check("存在不达标帧且带触发原因",
             all((r["verification"]["passed"]) or
                 (len(r["verification"]["fail_reasons"]) > 0)
                 for r in reports)
             and result["trend"]["n_failed"] > 0)
    ck.check("独立权重核对零超容差像素",
             all(a["mismatch_pixels"] == 0
                 for a in result["weight_audits"]))
    halo_ok = all(
        r["verification"]["checks"]["halo_mean_abs_error"]["value"]
        <= cfg.max_halo_mean_abs_error for r in reports)
    ck.check("光晕亮度全部达标", halo_ok)
    ck.check("趋势摘要含最差帧索引",
             all(k in result["trend"]["worst_frames"]
                 for k in ("background_sharpness", "edge_sharpness_ratio",
                           "halo_brightness", "halo_bad_area")))

    # 逐帧产物落盘检查
    for frame in range(cfg.n_frames):
        for fn in ("sharpness", "region_map", "exposure_flags",
                   "halo_markers", "weights_raw"):
            p = os.path.join(
                wd, "derived", f"cache_{fp}",
                f"frame_{frame:04d}", "stage1_arrays.npz")
            ck.check(f"frame{frame} 含 {fn}",
                     fn in np.load(p).files)
        ck.check(f"frame{frame} 融合帧落盘",
                 os.path.exists(os.path.join(
                     wd, "fused", f"cache_{fp}",
                     f"fused_{frame:04d}.npy")))

    # 5：参数变更增量重算 vs 全量
    overrides = {4: 0.55, 5: 1.5}
    affected = affected_frames(cfg, cfg, gain_overrides=overrides)
    wd_inc = os.path.join(WORK, "inc")
    prepare_dataset(wd_inc, cfg)
    run_full(wd_inc, cfg, reset=True, fingerprint=fp)
    prepare_dataset(wd_inc, cfg, gain_overrides=overrides)
    inc = run_incremental(wd_inc, cfg, affected,
                          gain_overrides=overrides)
    fp2 = dataset_fingerprint(cfg, overrides)
    wd_ref = os.path.join(WORK, "ref")
    prepare_dataset(wd_ref, cfg, gain_overrides=overrides)
    run_full(wd_ref, cfg, reset=True, fingerprint=fp2,
             gain_overrides=overrides)
    consistency = compare_workdirs(wd_inc, wd_ref, fp2, fp2, cfg)
    ck.check("增量仅重算受影响帧",
             inc["recomputed_frames"] == affected)
    ck.check("增量复用未受影响帧",
             len(inc["reused_stage1_frames"]) ==
             cfg.n_frames - len(affected))
    ck.check("增量与全量逐像素一致",
             consistency["identical"],
             f"div={consistency['total_divergent_pixels']}")

    # 7：中断续算
    wd_res = os.path.join(WORK, "resume")
    prepare_dataset(wd_res, cfg)
    run_full(wd_res, cfg, reset=True, fingerprint=fp,
             stop_after_stage1=5)
    stats_before = resume_stats(wd_res, fp)
    ck.check("中断后记录续算起点",
             stats_before["stage1_completed"] == 5
             and stats_before["resume_from_frame"] == 5)
    run_full(wd_res, cfg, reset=False, fingerprint=fp)
    stats_after = resume_stats(wd_res, fp)
    wd_res_ref = os.path.join(WORK, "resume_ref")
    prepare_dataset(wd_res_ref, cfg)
    run_full(wd_res_ref, cfg, reset=True, fingerprint=fp)
    resume_cmp = compare_workdirs(wd_res, wd_res_ref, fp, fp, cfg)
    ck.check("续算完成全部帧",
             stats_after["stage1_completed"] == cfg.n_frames
             and stats_after["fusion_completed"] == cfg.n_frames)
    ck.check("续算与全量逐像素一致",
             resume_cmp["identical"],
             f"div={resume_cmp['total_divergent_pixels']}")

    write_json(os.path.join(WORK, "selfcheck_result.json"),
               {"passed": ck.passed, "failed": ck.failed})
    print(f"\n自检结果：通过 {ck.passed}，失败 {ck.failed}")
    return 0 if ck.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
