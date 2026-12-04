"""命令行处理台入口。

用法：
    python -m jewelbench run --out artifacts/run
    python -m jewelbench replay
    python -m jewelbench verify
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .acceptance import evaluate
from .config import Config
from .diagnostics import per_pixel_diagnostics, replay_consistency, segment_summary
from .pipeline import Pipeline


def _save_npy(path: Path, arr):
    np.save(path, np.asarray(arr))


def run(out_dir: str, cfg: Config | None = None) -> dict:
    cfg = cfg or Config()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    pipe = Pipeline(cfg)
    result = pipe.run_full()

    # 逐焦面平场 / 增益 / alpha / 合成落盘
    for k, fr in enumerate(result.focus_results):
        _save_npy(out / f"flatfield_focus{k}.npy", fr.flat.corrected)
        _save_npy(out / f"gain_field_focus{k}.npy", fr.flat.gain_field)
        _save_npy(out / f"alpha_focus{k}.npy", fr.composite_result.alpha_effective)
        _save_npy(out / f"coverage_focus{k}.npy", fr.alpha_result.coverage_est)
    _save_npy(out / "composite.npy", result.composites)
    _save_npy(out / "misordered_composite.npy", result.misordered)
    _save_npy(out / "gain_truth.npy", result.sample.gain_truth)
    _save_npy(out / "seam_coverage_truth.npy", result.sample.seam_coverage_truth)

    # 局部重算：先标记掩码修改，增量运行，再与全量逐像素比对
    pipe.mark_mask_changed(focus_range=range(1, min(3, cfg.n_focus)))
    inc_result, inc_info = pipe.run_incremental()
    consistency = pipe.verify_incremental()

    # 确定性重放
    replay = replay_consistency(cfg)

    # 验收
    acceptance = evaluate(result)
    diag = per_pixel_diagnostics(result, focus=0)
    _save_npy(out / "diag_alpha_bbox.npy", diag["alpha"])
    _save_npy(out / "diag_coverage_bbox.npy", diag["coverage_estimate"])
    _save_npy(out / "diag_seam_span_bbox.npy", diag["seam_luma_span"])

    summary = {
        "config": cfg.to_dict(),
        "mask_report": {
            "repaint_area": result.masks.repaint_area,
            "protected_area": result.masks.protected_area,
            "repaint_bbox": result.masks.repaint_bbox,
            "protected_bbox": result.masks.protected_bbox,
            "overlap_count": result.masks.overlap_count,
            "overlap_positions": result.masks.overlap_positions.tolist(),
        },
        "flatfield": [
            {
                "focus": k,
                "nu_before": fr.flat.nu_before,
                "nu_after": fr.flat.nu_after,
                "gain_peak": fr.flat.gain_peak,
                "raw_gain_peak": fr.flat.raw_gain_peak,
                "gain_cap": fr.flat.gain_cap,
                "n_capped": fr.flat.n_capped,
                "center": fr.flat.center,
                "coeffs": fr.flat.coeffs.tolist(),
            }
            for k, fr in enumerate(result.focus_results)
        ],
        "out_of_bounds": {
            "count": result.focus_results[0].composite_result.n_out_of_bounds,
            "positions": result.focus_results[0].composite_result.out_of_bounds.tolist(),
        },
        "wrong_order": {
            "count": result.focus_results[0].composite_result.n_wrong_order,
        },
        "seam_segments": segment_summary(result, focus=0),
        "incremental": inc_info,
        "incremental_consistency": consistency,
        "replay_byte_identical": replay["byte_identical"],
        "acceptance": acceptance,
        "diagnostic_bbox": diag["bbox"],
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="珠宝微距平场/alpha/合成处理台")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run", help="运行完整流水线并落盘")
    p_run.add_argument("--out", default="artifacts/run")
    sub.add_parser("replay", help="仅校验固定种子重放逐字节一致")
    sub.add_parser("verify", help="运行并打印验收结论")
    args = parser.parse_args(argv)

    cfg = Config()
    if args.cmd == "replay":
        report = replay_consistency(cfg)
        print(json.dumps({"byte_identical": report["byte_identical"]}, indent=2))
        return
    summary = run(args.out if args.cmd == "run" else "artifacts/verify", cfg)
    if args.cmd == "verify":
        print(json.dumps(summary["acceptance"], indent=2, ensure_ascii=False))
        print("incremental all_consistent:",
              summary["incremental_consistency"]["all_consistent"])
        print("replay byte_identical:", summary["replay_byte_identical"])
    else:
        print(json.dumps({
            "out": args.out,
            "acceptance_passed": summary["acceptance"]["passed"],
            "incremental_all_consistent":
                summary["incremental_consistency"]["all_consistent"],
            "replay_byte_identical": summary["replay_byte_identical"],
        }, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
