"""命令行入口：``python -m pipe_tracker.cli``。

命令行示例::

    python -m pipe_tracker.cli \
        --sample-dir data/samples/sample_main \
        --config config/default.json \
        --output-dir output/sample_main

成功时在输出目录写出：

- ``trajectories.json``：恢复后的轨迹结果（遮挡区间、重连证据、置信度）；
- ``review_list.json``：需人工复核清单；
- ``count_report.json``：管段缺陷计数清单与内嵌真值核对报告。

样本缺帧（``E_FRAME_MISSING``）或特征维度不一致
（``E_FEATURE_DIM_MISMATCH``）等业务错误以退出码 2 终止。
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any

from .config import load_config
from .errors import BusinessError
from .tracker import build_count_report, build_review_list, build_trajectories, load_sample


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8")


def run_pipeline(sample_dir: str | Path, config_path: str | Path | None,
                 output_dir: str | Path) -> dict[str, Path]:
    """执行完整流水线并写出三份 JSON，返回产物路径。"""
    config = load_config(config_path)
    sample = load_sample(sample_dir)
    trajectories, reconnection_audit = build_trajectories(sample, config)
    review = build_review_list(trajectories, config)
    review["sample_id"] = sample.meta.get(
        "sample_id", Path(sample_dir).name)
    count_report = build_count_report(sample, trajectories, config)

    result_payload = {
        "schema": "pipe-tracker.trajectories/v1",
        "sample_id": sample.meta.get("sample_id", Path(sample_dir).name),
        "sample_dir": str(sample.sample_dir),
        "seed": sample.meta.get("seed"),
        "frame_count": sample.frame_count,
        "frame_width": sample.width,
        "frame_height": sample.height,
        "feature_dim": sample.feature_dim,
        "config_used": config,
        "shot_boundaries": sample.shot_boundaries,
        "track_count": len(trajectories),
        "reconnected_occlusion_count": sum(
            1 for traj in trajectories for occ in traj["occlusions"]
            if occ["status"] == "reconnected"),
        "review_track_count": sum(
            1 for traj in trajectories if traj["needs_review"]),
        "confidence_formula": (
            "confidence = w_app*(1-mean_app/appearance_threshold) + "
            "w_pos*(1-mean_pos/position_threshold_px) + "
            "w_occ*(1-min(1,total_missing_frames/span_frames)) + "
            "w_comp*(competition_score if competition else 1)"),
        "tracks": trajectories,
        "reconnection_audit": reconnection_audit,
    }

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {
        "trajectories": out / "trajectories.json",
        "review_list": out / "review_list.json",
        "count_report": out / "count_report.json",
    }
    _write_json(paths["trajectories"], result_payload)
    _write_json(paths["review_list"], review)
    _write_json(paths["count_report"], count_report)
    return paths


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pipe_tracker.cli",
        description="内窥缺陷轨迹恢复：遮挡重连、置信度与缺陷计数核对")
    parser.add_argument("--sample-dir", required=True,
                        help="样本目录（含 meta/frames/detections/shot_boundaries）")
    parser.add_argument("--config", required=True,
                        help="配置 JSON：外观/位置阈值、权重、容忍空帧数、复核阈值")
    parser.add_argument("--output-dir", required=True,
                        help="结果输出目录（不存在会创建）")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        paths = run_pipeline(args.sample_dir, args.config, args.output_dir)
    except BusinessError as exc:
        print(f"[业务错误 {exc.code}] {exc.message}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:  # noqa: BLE001 - CLI 顶层兜底，保证非零退出
        print(f"[内部错误] {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1

    print(f"[cli] 样本 {args.sample_dir} 处理完成")
    for name, path in paths.items():
        print(f"[cli] 写出 {name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
