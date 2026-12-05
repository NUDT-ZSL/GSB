"""命令行入口：generate / run / review / validate。"""

import argparse
import json
import sys
from pathlib import Path

from . import config as C
from .errors import PipelineError
from .generator import BASE_SEED, DEFAULT_SAMPLE_COUNT, write_samples
from .pipeline import run_pipeline
from .storage import connect, latest_run_id, review


def _print_error(error: PipelineError):
    print(str(error), file=sys.stderr)
    return 2


def cmd_generate(args):
    manifest = write_samples(
        Path(args.repo) / "samples", count=args.count, base_seed=args.seed
    )
    print(json.dumps({"generated": len(manifest)}, ensure_ascii=False))
    return 0


def cmd_run(args):
    summary = run_pipeline(
        args.repo,
        count=args.count,
        base_seed=args.seed,
        candidates=C.DEFAULT_CANDIDATES,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_review(args):
    connection = connect(Path(args.repo) / "out" / "film_archive.db")
    try:
        run_id = args.run_id or latest_run_id(connection)
        if run_id is None:
            raise PipelineError("E_NOT_FOUND", "数据库中没有可回查的运行记录")
        rows = review(
            connection,
            sample=args.sample,
            purpose=args.purpose,
            current_version=C.THRESHOLD_VERSION,
        )
        rows = [row for row in rows if row["run_id"] == run_id]
        stale = [row for row in rows if row["stale_threshold"]]
        payload = {
            "run_id": run_id,
            "current_threshold_version": C.THRESHOLD_VERSION,
            "rows": rows,
            "stale_count": len(stale),
            "stale_note": "stale_threshold=true 的结论依据旧版本阈值，不能作为当前依据"
            if stale
            else None,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    finally:
        connection.close()
    return 0


def cmd_validate(args):
    """触发各类非法输入防护的自检命令，供演示与测试调用。"""
    from .validation import (
        validate_candidates,
        validate_threshold_config,
        validate_truth_shapes,
    )

    kind = args.kind
    if kind == "candidate":
        from .config import EncodingCandidate

        validate_candidates(
            [EncodingCandidate("bad", C.FORMAT_JPEG, 101)]
        )
    elif kind == "threshold":
        from .config import PurposeThresholds, ThresholdConfig

        broken = ThresholdConfig(
            "broken",
            {
                "archive": PurposeThresholds(
                    "archive", {C.ZONE_FACE: C.ZoneRule(30.0, 0.9)}
                )
            },
        )
        validate_threshold_config(broken)
    elif kind == "truth":
        validate_truth_shapes({"image_height": 1, "image_width": 1})
    print("校验未触发，配置异常", file=sys.stderr)
    return 3


def build_parser():
    parser = argparse.ArgumentParser(prog="filmarchive", description="底片扫描修复评估管线")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(target):
        target.add_argument("--repo", default=".", help="仓库根目录")
        target.add_argument("--count", type=int, default=DEFAULT_SAMPLE_COUNT)
        target.add_argument("--seed", type=int, default=BASE_SEED)

    generate = sub.add_parser("generate", help="仅生成确定性样本")
    add_common(generate)
    generate.set_defaults(func=cmd_generate)

    run = sub.add_parser("run", help="执行完整管线")
    add_common(run)
    run.set_defaults(func=cmd_run)

    review_parser = sub.add_parser("review", help="按底片/用途回查分级结论")
    review_parser.add_argument("--repo", default=".")
    review_parser.add_argument("--run-id", default=None)
    review_parser.add_argument("--sample", default=None)
    review_parser.add_argument("--purpose", choices=["archive", "publish"], default=None)
    review_parser.set_defaults(func=cmd_review)

    validate = sub.add_parser("validate", help="非法输入防护自检")
    validate.add_argument(
        "kind", choices=["candidate", "threshold", "truth"]
    )
    validate.set_defaults(func=cmd_validate)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except PipelineError as error:
        return _print_error(error)


if __name__ == "__main__":
    sys.exit(main())
