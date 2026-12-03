from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .config import load_config, validate_config
from .errors import BusinessError
from .io_utils import write_json
from .pipeline import resume_pipeline, run_pipeline
from .query import AssociationQueryService
from .vectorstore import VectorStore

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = PROJECT_ROOT.parent
DEFAULT_CONFIG = PROJECT_ROOT / "configs" / "default.json"
DEFAULT_OUTPUT = WORKSPACE_ROOT / "results" / "run_main"


class BusinessArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise BusinessError("E_CLI_INVALID_ARGUMENT", message, exit_code=2)


def build_parser() -> argparse.ArgumentParser:
    parser = BusinessArgumentParser(
        prog="python -m furnace_contrast.cli",
        description="玻璃熔窑多源时序对比编码、关联查询与检查点续训",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="合成数据、训练并产出全部结果")
    run_parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="JSON 配置文件路径")
    run_parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT), help="结果目录")
    run_parser.add_argument("--epochs", type=int, default=None, help="覆盖配置中的训练轮数")
    run_parser.add_argument("--seed", type=int, default=None, help="覆盖固定随机种子")

    query_parser = subparsers.add_parser("query", help="从落盘向量库执行关联/反向检索")
    query_parser.add_argument("--run-dir", required=True, help="一次 run 的结果目录")
    query_parser.add_argument("--segment-id", default=None, help="异常片段编号，例如 SEG-K01-W002")
    query_parser.add_argument("--category", default=None, help="缺陷类别名称或代码，例如 边部气泡/EDGE_BUBBLE")
    query_parser.add_argument("--top-k", type=int, default=None, help="支撑近邻数量")
    query_parser.add_argument("--output", default=None, help="将查询 JSON 写入该文件")

    resume_parser = subparsers.add_parser("resume", help="从最近检查点续训并校验配置指纹")
    resume_parser.add_argument("--run-dir", required=True, help="包含 run_config.json 与 checkpoints 的结果目录")
    resume_parser.add_argument("--checkpoint", default=None, help="检查点路径，默认 checkpoints/latest_checkpoint.npz")
    resume_parser.add_argument("--target-epochs", type=int, default=None, help="续训后的总轮数")

    return parser


def _run_command(args: argparse.Namespace) -> dict:
    cfg = load_config(args.config)
    if args.epochs is not None:
        cfg.epochs = args.epochs
    if args.seed is not None:
        cfg.seed = args.seed
    if args.output_dir:
        cfg.output_dir = args.output_dir
    validate_config(cfg)

    summary = run_pipeline(cfg, args.output_dir)
    return {
        "status": "success",
        "run_summary_file": str(Path(args.output_dir) / "run_summary.json"),
        "config_fingerprint": summary["config_fingerprint"],
        "epochs_completed": summary["training_summary"]["epochs_completed"],
        "final_loss_total": summary["training_summary"]["final_loss_total"],
        "validation_overall": summary["validation_summary"],
        "weak_defect_categories": summary["weak_defect_categories"],
    }


def _query_command(args: argparse.Namespace) -> dict:
    if not args.segment_id and not args.category:
        raise BusinessError(
            "E_QUERY_TARGET_REQUIRED",
            "query 必须至少提供 --segment-id 或 --category 之一",
            2,
        )

    store = VectorStore.load(args.run_dir)
    service = AssociationQueryService(store)
    result: dict = {"run_dir": args.run_dir, "config_fingerprint": store.config_fingerprint}

    if args.segment_id:
        result["segment_query"] = service.query_segment(args.segment_id, top_k=args.top_k)
    if args.category:
        result["category_reverse_query"] = service.reverse_search_category(
            args.category, top_k=args.top_k or 10
        )
    return result


def _resume_command(args: argparse.Namespace) -> dict:
    summary = resume_pipeline(args.run_dir, args.checkpoint, args.target_epochs)
    return {
        "status": "success",
        "run_summary_file": str(Path(args.run_dir) / "run_summary.json"),
        "resume": summary.get("resume"),
        "epochs_completed": summary["training_summary"]["epochs_completed"],
        "final_loss_total": summary["training_summary"]["final_loss_total"],
        "validation_overall": summary["validation_summary"],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        if args.command == "run":
            payload = _run_command(args)
        elif args.command == "query":
            payload = _query_command(args)
            if args.output:
                write_json(args.output, payload)
                print(json.dumps({"status": "success", "output_file": args.output}, ensure_ascii=False, indent=2))
                return 0
        elif args.command == "resume":
            payload = _resume_command(args)
        else:  # pragma: no cover
            raise BusinessError("E_CLI_INVALID_ARGUMENT", f"未知命令: {args.command}", 2)

        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    except BusinessError as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        return exc.exit_code
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - CLI boundary must emit business-prefixed errors
        print(f"E_RUNTIME_ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 99


if __name__ == "__main__":
    raise SystemExit(main())
