"""Command-line interface for the offline braille distillation toolkit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .errors import BusinessError, error_payload
from .pipeline import read_run, run_pipeline, validate_config, write_json


def default_config() -> dict:
    """Return the deterministic default run configuration."""
    return {
        "seed": 20261204,
        "base_model": {
            "hidden_dim": 96,
            "embed_dim": 32,
            "seed": 20261204,
        },
        "data": {
            "train_per_domain": 180,
            "val_per_domain": 60,
            "seed": 7001,
            "min_len": 8,
            "max_len": 20,
        },
        "student": {
            "hidden_dim": 96,
            "layers": 1,
            "lora_rank": 6,
        },
        "adapter": {
            "rank": 40,
            "alpha": 40.0,
            "margin": 3.0,
            "per_domain": {
                "current": {"rank": 40, "alpha": 40.0},
                "pinyin": {"rank": 38, "alpha": 40.0},
                "science": {"rank": 40, "alpha": 41.0},
            },
        },
        "distillation": {
            "temperature": 2.0,
            "entropy_check_temperatures": [0.5, 1.0, 2.0, 4.0, 8.0],
            "entropy_check_sample_limit": 256,
            # Routed ensembles retain cross-domain teacher interference while
            # emphasizing the domain owning each training sample group.
            "routing_weights": {
                "current": {"current": 0.82, "pinyin": 0.11, "science": 0.07},
                "pinyin": {"current": 0.08, "pinyin": 0.84, "science": 0.08},
                "science": {"current": 0.07, "pinyin": 0.09, "science": 0.84},
            },
        },
        "training": {
            "epochs": 35,
            "batch_size": 64,
            "learning_rate": 0.012,
            "soft_loss_weight": 0.55,
            "hard_loss_weight": 0.45,
            "special_class_weight": 2.5,
        },
        "quantization": {
            "block_size": 128,
            "axis": "flat",
            "zero_block_policy": "zero_scale_passthrough",
            "out_of_range_policy": "clamp_and_flag",
        },
        "thresholds": {
            "current": {
                "max_next_token_loss": 0.05,
                "max_segment_loss": 0.05,
                "max_word_boundary_loss": 0.05,
            },
            "pinyin": {
                "max_next_token_loss": 0.07,
                "max_segment_loss": 0.07,
                "max_word_boundary_loss": 0.07,
            },
            "science": {
                "max_next_token_loss": 0.06,
                "max_segment_loss": 0.06,
                "max_word_boundary_loss": 0.06,
            },
            "min_compression_ratio": 4.0,
        },
        "benchmark": {
            "batch_size": 128,
            "repeats": 51,
            "warmup": 5,
        },
    }


def strict_config() -> dict:
    """A deliberately strict threshold variant used by the acceptance test.

    Zero accuracy-loss tolerance and an unattainable compression ratio force a
    REJECT verdict, demonstrating that the adjudication flips consistently when
    thresholds change while the underlying metrics stay identical.
    """
    config = default_config()
    config["thresholds"] = {
        "current": {
            "max_next_token_loss": 0.0,
            "max_segment_loss": 0.0,
            "max_word_boundary_loss": 0.0,
        },
        "pinyin": {
            "max_next_token_loss": 0.0,
            "max_segment_loss": 0.0,
            "max_word_boundary_loss": 0.0,
        },
        "science": {
            "max_next_token_loss": 0.0,
            "max_segment_loss": 0.0,
            "max_word_boundary_loss": 0.0,
        },
        "min_compression_ratio": 1000.0,
    }
    return config


def setup_workspace(workspace: Path) -> dict:
    """Create the four required directories and persist the default config."""
    for directory in ("config", "adapters", "samples", "runs"):
        (workspace / directory).mkdir(parents=True, exist_ok=True)
    config = default_config()
    config_path = workspace / "config" / "run_config.json"
    write_json(config_path, config)
    return {"config_path": str(config_path), "directories": ["config", "adapters", "samples", "runs"]}


def load_config(path: Path) -> dict:
    """Load and validate a JSON run configuration."""
    with path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    validate_config(config)
    return config


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="braille-distill",
        description="离线 LoRA 教师集成蒸馏、分块 int8 量化与裁决工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    setup = subparsers.add_parser("setup", help="创建目录并写入默认配置")
    setup.add_argument("--workspace", default=".")

    run = subparsers.add_parser("run", help="执行完整蒸馏量化流水线")
    run.add_argument("--workspace", default=".")
    run.add_argument("--config", default=None)
    run.add_argument("--run-id", required=True)

    read = subparsers.add_parser("read", help="按运行标识复核完整运行记录")
    read.add_argument("--workspace", default=".")
    read.add_argument("--run-id", default=None)

    verify = subparsers.add_parser(
        "acceptance", help="运行内置验收检查（基线、损失、误差、压缩比、阈值一致性）"
    )
    verify.add_argument("--workspace", default=".")

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point returning process exit codes."""
    parser = build_parser()
    args = parser.parse_args(argv)
    workspace = Path(args.workspace).resolve()
    try:
        if args.command == "setup":
            result = setup_workspace(workspace)
            print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "run":
            config_path = (
                Path(args.config)
                if args.config
                else workspace / "config" / "run_config.json"
            )
            config = load_config(config_path)
            result = run_pipeline(config, args.run_id, workspace)
            print(
                json.dumps(
                    {
                        "ok": True,
                        "run_id": result["run_id"],
                        "run_dir": result["run_dir"],
                        "verdict": result["verdict"]["final_conclusion"],
                        "accepted": result["verdict"]["accepted"],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "read":
            result = read_run(args.run_id, workspace)
            summary = {
                "ok": True,
                "run_id": result["run_id"],
                "records": sorted(result["records"].keys()),
                "verdict": result["records"]["verdict"]["final_conclusion"],
            }
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        if args.command == "acceptance":
            from .acceptance import run_acceptance

            result = run_acceptance(workspace)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["ok"] else 2

    except BusinessError as error:
        print(json.dumps(error_payload(error), ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    except (FileNotFoundError, FileExistsError, ValueError, KeyError) as error:
        print(
            json.dumps({"ok": False, "error_code": "BD-201", "error_message": str(error)},
                       ensure_ascii=False, indent=2),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
