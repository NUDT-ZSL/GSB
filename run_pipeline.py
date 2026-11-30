"""组件入口：执行宠物动作视频生成或从日志重放。

示例：
  python run_pipeline.py generate \
      --image sample_data/first_frame_seed42.png \
      --text "猫从坐姿起身向画面右侧行走并转头，持续12帧" \
      --seed 42 --frames 12 --out output
  python run_pipeline.py replay --log output/generation_log.json
"""

from __future__ import annotations

import argparse
import json
import sys

from pet_motion import GenerationConfig, PetMotionError, replay_from_log, run_generation


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="宠物动作视频预测组件")
    subparsers = parser.add_subparsers(dest="command", required=True)

    gen = subparsers.add_parser("generate", help="执行生成")
    gen.add_argument("--image", required=True, help="首帧图像路径")
    gen.add_argument("--text", required=True, help="中文行为描述")
    gen.add_argument("--seed", type=int, required=True, help="固定随机种子")
    gen.add_argument("--frames", type=int, required=True, help="输出帧数")
    gen.add_argument("--step-length", type=float, default=1.0, help="时序步长")
    gen.add_argument("--out", default="output", help="输出文件夹")
    gen.add_argument(
        "--hist-threshold", type=float, default=0.05, help="直方图差异阈值"
    )

    replay = subparsers.add_parser("replay", help="从日志重放并校验")
    replay.add_argument("--log", required=True, help="generation_log.json 路径")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    try:
        if args.command == "generate":
            config = GenerationConfig(
                image_path=args.image,
                behavior_text=args.text,
                seed=args.seed,
                num_frames=args.frames,
                step_length=args.step_length,
                hist_threshold=args.hist_threshold,
                output_dir=args.out,
            )
            log = run_generation(config)
            summary = {
                "output_dir": args.out,
                "frames": len(log["frame_checksums"]),
                "incremental": log["incremental"],
                "consistency": log["metrics"]["condition_consistency"]["match_score"],
                "low_confidence": log["metrics"]["condition_consistency"]["low_confidence"],
                "hist_distance_max": log["metrics"]["appearance_preservation"][
                    "hist_distance_max"
                ],
                "flow_smoothness_p90": log["metrics"]["flow_smoothness"][
                    "flow_change_p90"
                ],
            }
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        result = replay_from_log(args.log)
        print(
            json.dumps(
                {
                    "replay_ok": True,
                    "frames_replayed": result["frames_replayed"],
                    "frame_checksums_match": result["frame_checksums_match"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    except PetMotionError as exc:
        print(json.dumps({"ok": False, "error_code": exc.code,
                          "message": str(exc)}, ensure_ascii=False),
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
