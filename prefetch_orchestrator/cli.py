"""Command-line interface for generation, orchestration, query, and verify."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .generator import DEFAULT_SEED, generate_scenario
from .ledger import finalize_ledger, run_scenario, verify_ledger, write_outputs
from .model import canonical_json, read_json
from .query import query_batch, query_step


DEFAULT_OUTPUT = "artifacts"
DEFAULT_LEDGER = "artifacts/ledger.json"
DEFAULT_INPUT = "artifacts/input.json"


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m prefetch_orchestrator",
        description="固定种子离线调查终端预取/通信编排内核",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="生成场景并写出完整账目")
    run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run.add_argument("--input", type=Path, default=None, help="复用已持久化输入")
    run.add_argument("--out", type=Path, default=Path(DEFAULT_OUTPUT))

    query = subparsers.add_parser("query", help="按步骤或批次定位账目")
    query.add_argument("--ledger", type=Path, default=Path(DEFAULT_LEDGER))
    query.add_argument("--step", type=int, default=None)
    query.add_argument("--batch", type=str, default=None)
    query.add_argument("--depth", type=int, default=None)

    verify = subparsers.add_parser("verify", help="从输入重算并校验账目")
    verify.add_argument("--input", type=Path, default=Path(DEFAULT_INPUT))
    verify.add_argument("--ledger", type=Path, default=Path(DEFAULT_LEDGER))
    verify.add_argument("--seed", type=int, default=None)
    return parser


def _command_run(args: argparse.Namespace) -> int:
    if args.input is not None:
        scenario = read_json(args.input)
    else:
        scenario = generate_scenario(args.seed)
    result = run_scenario(scenario)
    paths = write_outputs(args.out, scenario, result)
    recommendation = result["recommendation"]
    recommended = recommendation["recommended_candidate"]
    print(f"seed={scenario['generator']['seed']} input={paths['input']}")
    print(
        "queue: accepted={accepted} dropped={dropped} deferred={deferred} "
        "batches={batches} last={last}".format(
            accepted=result["queue"]["summary"]["accepted_sample_count"],
            dropped=result["queue"]["summary"]["dropped_sample_count"],
            deferred=result["queue"]["summary"]["deferred_sample_count"],
            batches=result["queue"]["summary"]["batch_count"],
            last=result["queue"]["summary"]["last_batch_sample_count"],
        )
    )
    print(
        "recommended_depth={depth} actionable_idle={idle} "
        "buffer_peak={buffer}/{buffer_cap} gpu_peak={gpu}/{gpu_cap}".format(
            depth=recommendation["recommended_depth"],
            idle=recommended["metrics"]["comm_idle_duration"],
            buffer=recommended["metrics"]["buffer_peak_samples"],
            buffer_cap=scenario["config"]["buffer_capacity_samples"],
            gpu=recommended["metrics"]["gpu_peak_per_card_samples"],
            gpu_cap=scenario["config"]["gpu_capacity_per_card_samples"],
        )
    )
    print(
        "order_consistent={ok} acceptance={acceptance}".format(
            ok=result["order_consistency"]["consistent"],
            acceptance="PASS" if result["acceptance_ok"] else "FAIL",
        )
    )
    print(f"ledger={paths['ledger']}")
    print(f"timeline={paths['timeline_csv']}")
    return 0 if result["acceptance_ok"] else 1


def _command_query(args: argparse.Namespace) -> int:
    ledger = read_json(args.ledger)
    if args.step is None and args.batch is None:
        summary = {
            "recommended_depth": ledger["index"]["recommended_depth"],
            "steps": list(ledger["index"]["by_step"].keys()),
            "batches": list(ledger["index"]["by_batch"].keys()),
            "locator_hints": ledger["index"]["locator_hints"],
        }
        _print_json(summary)
        return 0

    output: dict[str, Any] = {}
    try:
        if args.step is not None:
            output["step"] = query_step(ledger, args.step, args.depth)
        if args.batch is not None:
            output["batch"] = query_batch(ledger, args.batch, args.depth)
    except KeyError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    _print_json(output)
    return 0


def _command_verify(args: argparse.Namespace) -> int:
    scenario = read_json(args.input)
    recorded_ledger = read_json(args.ledger)
    seed_match = None
    if args.seed is not None:
        generated = generate_scenario(args.seed)
        seed_match = canonical_json(generated) == canonical_json(scenario)
    result = run_scenario(scenario)
    verification = verify_ledger(result, recorded_ledger)
    output = {
        "seed_match": seed_match,
        "input_checksum": result["input_checksum"],
        "acceptance_ok": result["acceptance_ok"],
        "checks": result["acceptance_checks"],
        **verification,
    }
    _print_json(output)
    ok = verification["ok"] and result["acceptance_ok"]
    if seed_match is False:
        ok = False
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        return _command_run(args)
    if args.command == "query":
        return _command_query(args)
    if args.command == "verify":
        return _command_verify(args)
    parser.error("unknown command")
    return 2
