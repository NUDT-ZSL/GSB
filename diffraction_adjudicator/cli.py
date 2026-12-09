"""Command-line entrypoint."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import torch

from . import COMPONENT_NAME, __version__
from .audit import audit_run
from .config import MASTER_SEED, RunConfig, default_data_dir, default_reports_dir
from .corpus import (
    generate_default_datasets,
    load_dataset,
    load_model_for_dataset,
)
from .io_utils import read_json, read_jsonl
from .metrics import set_single_thread_environment
from .runner import run_inference
from .scenarios import (
    _readback_batch,
    _readback_sample,
    run_all_scenarios,
)


class CliError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m diffraction_adjudicator.cli",
        description="衍射候选反射强度混合精度推理与归属裁决",
    )
    parser.add_argument(
        "--version", action="version",
        version=f"{COMPONENT_NAME} {__version__}",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    generate = sub.add_parser("generate", help="生成固定种子语料、模型与全精度真值")
    generate.add_argument("--data", default=str(default_data_dir()))

    run = sub.add_parser("run", help="运行单个微批次/窗口/投递配置")
    run.add_argument("--dataset", required=True)
    run.add_argument("--data", default=str(default_data_dir()))
    run.add_argument("--out", required=True)
    run.add_argument("--microbatch", type=int, default=4)
    run.add_argument("--window", type=int, default=4)
    run.add_argument("--delivery-seed", type=int, default=MASTER_SEED)
    run.add_argument("--dtype", choices=["float16", "bfloat16"], default="float16")
    run.add_argument("--no-amp", action="store_true")
    run.add_argument("--no-cache", action="store_true")

    all_cmd = sub.add_parser("all", help="生成并运行全部验收场景")
    all_cmd.add_argument("--data", default=str(default_data_dir()))
    all_cmd.add_argument("--reports", default=str(default_reports_dir()))
    all_cmd.add_argument("--regenerate", action="store_true")

    verify = sub.add_parser("verify", help="回读并复核某次运行")
    verify.add_argument("--dataset", required=True)
    verify.add_argument("--data", default=str(default_data_dir()))
    verify.add_argument("--run-dir", required=True)

    sample = sub.add_parser("sample", help="按样本标识回读完整凭据")
    sample.add_argument("--run-dir", required=True)
    sample.add_argument("--sample-id", required=True)

    batch = sub.add_parser("batch", help="按观测批标识回读汇总与样本清单")
    batch.add_argument("--run-dir", required=True)
    batch.add_argument("--batch-id", required=True)

    window = sub.add_parser("window", help="按窗口标识回读窗口账目")
    window.add_argument("--run-dir", required=True)
    window.add_argument("--window-id", required=True)
    return parser


def _cmd_generate(args) -> int:
    summary = generate_default_datasets(args.data)
    print(f"[generate] datasets={len(summary['datasets'])} data={Path(args.data).resolve()}")
    for name, item in summary["datasets"].items():
        print(
            f"  {name}: samples={item['sample_count']} "
            f"batches={item['batch_count']} padded_width={item['padded_width']}"
        )
    return 0


def _cmd_run(args) -> int:
    dataset = load_dataset(args.data, args.dataset)
    model, _ = load_model_for_dataset(dataset)
    config = RunConfig(
        name=f"{args.dataset}_B{args.microbatch}_W{args.window}_{args.delivery_seed}",
        microbatch_size=args.microbatch,
        window_microbatches=args.window,
        delivery_seed=args.delivery_seed,
        amp_enabled=not args.no_amp,
        cache_enabled=not args.no_cache,
        reduce_dtype=args.dtype,
    )
    summary = run_inference(dataset, model, config, args.out)
    auditing = audit_run(args.out, dataset)
    print(
        f"[run] samples={summary['attribution']['processed_sample_count']} "
        f"max_abs_dev={summary['scores']['max_abs_deviation']:.6g} "
        f"max_batch_rel={summary['batches']['max_relative_error']:.6g} "
        f"cross_window_cache={summary['cache']['cross_window_misuse_count']} "
        f"audit={'PASS' if auditing['overall_pass'] else 'FAIL'}"
    )
    print(f"[run] ledger={Path(args.out).resolve()}")
    return 0 if summary["overall_pass"] and auditing["overall_pass"] else 4


def _cmd_all(args) -> int:
    acceptance = run_all_scenarios(
        args.data, args.reports, regenerate=args.regenerate,
    )
    print(f"[all] overall_pass={acceptance['overall_pass']}")
    for name, passed in acceptance["checks"].items():
        print(f"  {'PASS' if passed else 'FAIL'} {name}")
    perf = acceptance["scenarios"]["perf"]
    perf_json = read_json(perf["path"])
    print(
        f"[all] perf time_ratio={perf_json['time_ratio']:.3f} "
        f"peak_rss={perf_json['peak_rss_mb']:.1f}MiB"
    )
    print(
        f"[all] report={Path(args.reports).resolve() / 'ACCEPTANCE_REPORT.md'}"
    )
    return 0 if acceptance["overall_pass"] else 5


def _cmd_verify(args) -> int:
    dataset = load_dataset(args.data, args.dataset)
    auditing = audit_run(args.run_dir, dataset)
    print(f"[verify] overall_pass={auditing['overall_pass']}")
    for check in auditing["checks"]:
        print(
            f"  {'PASS' if check['passed'] else 'FAIL'} "
            f"{check['check_id']}: {check['detail']}"
        )
    return 0 if auditing["overall_pass"] else 4


def _cmd_sample(args) -> int:
    result = _readback_sample(args.run_dir, args.sample_id)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result["found"] else 3


def _cmd_batch(args) -> int:
    result = _readback_batch(args.run_dir, args.batch_id)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result["found"] else 3


def _cmd_window(args) -> int:
    path = Path(args.run_dir) / "window_summary.jsonl"
    if not path.exists():
        raise CliError("LEDGER_MISSING", f"窗口账目缺失: {path}")
    records = read_jsonl(path)
    selected = [
        record for record in records if record["window_id"] == args.window_id
    ]
    print(json.dumps(selected, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if selected else 3


def main(argv: list[str] | None = None) -> int:
    set_single_thread_environment()
    try:
        torch.set_num_threads(1)
    except Exception:
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            return _cmd_generate(args)
        if args.command == "run":
            return _cmd_run(args)
        if args.command == "all":
            return _cmd_all(args)
        if args.command == "verify":
            return _cmd_verify(args)
        if args.command == "sample":
            return _cmd_sample(args)
        if args.command == "batch":
            return _cmd_batch(args)
        if args.command == "window":
            return _cmd_window(args)
    except CliError as exc:
        print(f"[error:{exc.code}] {exc}", file=sys.stderr)
        return 3
    except FileNotFoundError as exc:
        print(f"[error:DATA_MISSING] {exc}", file=sys.stderr)
        return 3
    except ValueError as exc:
        print(f"[error:INVALID_INPUT] {exc}", file=sys.stderr)
        return 3
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
