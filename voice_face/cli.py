"""Command-line entry point for offline batch generation and replay."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .assets import load_character_asset, load_viseme_table
from .config import GenerationConfig
from .errors import BusinessError, E_INTERNAL
from .pipeline import DEFAULT_ASSET_PATH, DEFAULT_VISEME_PATH
from .runner import run_batch
from .snapshot import replay_snapshot


def _build_config(args: argparse.Namespace) -> GenerationConfig:
    return GenerationConfig(
        seed=args.seed,
        steps=args.steps,
        frame_size=args.frame_size,
        hop_samples=args.hop_samples,
        f0_min=args.f0_min,
        f0_max=args.f0_max,
        voiced_threshold=args.voiced_threshold,
        silence_threshold=args.silence_threshold,
        high_energy_threshold=args.high_energy_threshold,
        high_peak_threshold=args.high_peak_threshold,
        smooth_window=args.smooth_window,
        smooth_alpha=args.smooth_alpha,
        smooth_strength_threshold=args.smooth_strength_threshold,
        noise_scale=args.noise_scale,
        low_score_threshold=args.low_score_threshold,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="voice-face",
        description=(
            "离线语音驱动表情参数、面部网格形变、音素核验与可复现快照"
        ),
    )
    parser.add_argument("--audio-dir", "--audio", required=True, help="语音片段目录")
    parser.add_argument(
        "--annotation-dir",
        "--annotations",
        required=True,
        help="逐音素边界标注目录",
    )
    parser.add_argument(
        "--emotion-file",
        "--emotion-table",
        help="情绪标签表（CSV/TSV/JSON），重放快照时不需要",
    )
    parser.add_argument("--output-dir", "--output", required=True, help="输出目录")
    parser.add_argument(
        "--asset",
        default=str(DEFAULT_ASSET_PATH),
        help=f"角色网格与表情基描述 JSON（默认 {DEFAULT_ASSET_PATH}）",
    )
    parser.add_argument(
        "--viseme-table",
        default=str(DEFAULT_VISEME_PATH),
        help=f"音素-口型对照表 JSON（默认 {DEFAULT_VISEME_PATH}）",
    )
    parser.add_argument("--snapshot", help="按快照重跑指定片段，而不是批量生成")
    parser.add_argument("--seed", type=int, default=GenerationConfig.seed)
    parser.add_argument("--steps", type=int, default=GenerationConfig.steps)
    parser.add_argument(
        "--frame-size", type=int, default=GenerationConfig.frame_size
    )
    parser.add_argument(
        "--hop", "--hop-samples", dest="hop_samples", type=int,
        default=GenerationConfig.hop_samples,
    )
    parser.add_argument("--f0-min", type=float, default=GenerationConfig.f0_min)
    parser.add_argument("--f0-max", type=float, default=GenerationConfig.f0_max)
    parser.add_argument(
        "--voiced-threshold",
        type=float,
        default=GenerationConfig.voiced_threshold,
    )
    parser.add_argument(
        "--silence-threshold",
        type=float,
        default=GenerationConfig.silence_threshold,
    )
    parser.add_argument(
        "--high-energy-threshold",
        type=float,
        default=GenerationConfig.high_energy_threshold,
    )
    parser.add_argument(
        "--high-peak-threshold",
        type=float,
        default=GenerationConfig.high_peak_threshold,
    )
    parser.add_argument(
        "--smooth-window",
        type=int,
        default=GenerationConfig.smooth_window,
    )
    parser.add_argument(
        "--smooth-alpha",
        type=float,
        default=GenerationConfig.smooth_alpha,
    )
    parser.add_argument(
        "--smooth-strength-threshold",
        type=float,
        default=GenerationConfig.smooth_strength_threshold,
    )
    parser.add_argument(
        "--noise-scale",
        type=float,
        default=GenerationConfig.noise_scale,
    )
    parser.add_argument(
        "--low-score-threshold",
        type=float,
        default=GenerationConfig.low_score_threshold,
    )
    return parser


def _print_json(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    config = _build_config(args)
    try:
        config.validate()
        if args.snapshot:
            asset = load_character_asset(args.asset)
            visemes = load_viseme_table(args.viseme_table)
            artifacts = replay_snapshot(
                snapshot_path=args.snapshot,
                audio_dir=args.audio_dir,
                annotation_dir=args.annotation_dir,
                output_dir=args.output_dir,
                asset=asset,
                visemes=visemes,
            )
            _print_json(
                {
                    "status": "ok",
                    "code": "OK",
                    "clip": artifacts.clip,
                    "frame_count": artifacts.features.frame_count,
                    "parameters_sha256": artifacts.parameter_sha256,
                    "deformation_sha256": artifacts.deformation_sha256,
                    "low_score_count": len(
                        artifacts.verification.low_segments
                    ),
                }
            )
            return 0
        if not args.emotion_file:
            raise BusinessError(
                "E_INPUT", "批量生成必须提供 --emotion-file"
            )
        summary = run_batch(
            audio_dir=args.audio_dir,
            annotation_dir=args.annotation_dir,
            emotion_file=args.emotion_file,
            output_dir=args.output_dir,
            config=config,
            asset_path=args.asset,
            viseme_path=args.viseme_table,
        )
        _print_json(
            {
                "status": summary["status"],
                "counts": summary["counts"],
                "summary": str(Path(args.output_dir) / "summary.json"),
                "results": summary["results"],
            }
        )
        if summary["status"] == "completed":
            return 0
        if summary["status"] == "partial_failure":
            return 1
        return 2
    except BusinessError as error:
        _print_json({"status": "failed", **error.to_dict()})
        return 1
    except Exception as exc:
        _print_json(
            {
                "status": "failed",
                "code": E_INTERNAL,
                "message": f"未处理异常: {exc}",
            }
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
