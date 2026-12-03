"""验收自检：真值核对、独立光学参考核对、同种子重跑一致性。"""

from __future__ import annotations

import os

import numpy as np

from .config import RunConfig
from .errors import InputError
from .generator import DEGRADE_KINDS
from .pipeline import run_pipeline


def run_selftest(out_root: str, seed: int = 42, frames: int = 24) -> dict:
    """执行验收项并返回每项 PASS/FAIL。"""
    results = {}
    os.makedirs(out_root, exist_ok=True)

    # 1) 正常样本：形态偏差应在阈值内，光学参考核对通过
    cfg = RunConfig(seed=seed, frames=frames, width=320, height=240, turbidity=0.6)
    run = run_pipeline(cfg, os.path.join(out_root, "accept_normal"))
    checks = run["checklist"]["checks"]
    results["normal_joint_deviation_within_threshold"] = checks["joint_deviation"][
        "passed"
    ]
    results["normal_optics_reference_match"] = checks["optics_reference"]["passed"]
    results["normal_smoothness_ok"] = checks["smoothness"]["passed"]
    results["optics_monotonicity"] = checks["optics_monotonicity"]["passed"]

    # 2) 同种子重跑：逐帧像素与潜变量序列完全一致
    cfg_re = RunConfig(seed=seed, frames=frames, width=320, height=240, turbidity=0.6)
    rerun = run_pipeline(
        cfg_re, os.path.join(out_root, "accept_rerun"), write_frames=False
    )
    first_pixels = run_pipeline(
        RunConfig(seed=seed, frames=frames, width=320, height=240, turbidity=0.6),
        os.path.join(out_root, "accept_rerun_ref"),
        write_frames=False,
    )
    pixels_equal = all(
        np.array_equal(a, b) for a, b in zip(first_pixels["pixels"], rerun["pixels"])
    )
    results["determinism_pixels_identical"] = bool(pixels_equal)
    results["determinism_latents_identical"] = bool(
        np.array_equal(first_pixels["latents"], rerun["latents"])
    )

    # 3) 高/低浑浊两组：可见度不足帧数随浑浊度上升不减少
    counts = []
    for tau in (0.2, 1.5, 3.5):
        r = run_pipeline(
            RunConfig(seed=seed, frames=frames, width=320, height=240, turbidity=tau),
            os.path.join(out_root, f"accept_turb_{tau}"),
            write_frames=False,
        )
        counts.append(r["checklist"]["checks"]["visibility"]["insufficient_count"])
    results["visibility_count_nondecreasing_with_turbidity"] = all(
        counts[i] <= counts[i + 1] for i in range(len(counts) - 1)
    )
    results["visibility_counts_low_to_high"] = counts

    # 4) 三类退化样本：输入校验须以 E_INPUT 拒绝或核验须标记
    for kind in DEGRADE_KINDS:
        cfg_d = RunConfig(
            seed=seed, frames=frames, width=320, height=240, turbidity=0.6
        )
        try:
            run_pipeline(
                cfg_d,
                os.path.join(out_root, f"accept_degrade_{kind}"),
                degrade=kind,
                write_frames=False,
            )
            # 关节越界不触发 E_INPUT，由核验清单标记出界关节
            if kind == "joint-out-of-bounds":
                recs = load_records_silent(
                    os.path.join(out_root, f"accept_degrade_{kind}")
                )
                results[f"degrade_{kind}_flagged"] = any(
                    not rec["in_frame"] for rec in recs
                )
            else:
                results[f"degrade_{kind}_rejected"] = False
        except InputError:
            results[f"degrade_{kind}_rejected_with_E_INPUT"] = True

    passed = all(
        v if isinstance(v, bool) else True for v in results.values()
    )
    return {"passed": passed, "results": results}


def load_records_silent(run_dir: str) -> list:
    from .records import load_records

    try:
        return load_records(run_dir)
    except InputError:
        return []
