from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from .comparison import first_json_difference
from .engine import ReplayEngine
from .errors import InputError
from .generator import build_sample_scenario, build_truth
from .incremental import run_incremental_adjustment
from .jsonio import canonical_sha256, read_json, write_json
from .model import load_scenario


DEFAULT_INPUT = "data/generated/input.json"
DEFAULT_TRUTH = "data/generated/truth.json"
DEFAULT_REPLAY_DIR = "data/generated/replay"
DEFAULT_VERIFICATION = "data/generated/verification.json"
DEFAULT_ADJUSTMENT = "data/generated/adjustment.json"

_CHANGE_PATTERN = re.compile(r"^([^:=]+):([^=]+)=(-?\d+)$")


def _replay_payload(result: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    return {
        "usage_ledger": result["usage_ledger"],
        "channel_usage": result["channel_usage"],
        "accounts": result["accounts"],
        "lendable_upper": result["lendable_upper"],
        "lendable_history": result["lendable_history"],
        "loans": result["loans"],
        "borrow_grants": result["borrow_grants"],
        "borrow_rejections": result["borrow_rejections"],
        "loan_returns": result["loan_returns"],
        "recoveries": result["recoveries"],
        "guarantee_checks": result["guarantee_checks"],
        "suppression": result["suppression"],
        "suppression_events": result["suppression_events"],
        "suppression_deductions": result["suppression_deductions"],
    }


def run_replay(
    input_path: str,
    out_dir: str,
    result_path: str | None = None,
) -> dict[str, Any]:
    scenario = load_scenario(read_json(input_path))
    result = ReplayEngine(scenario).run()
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    for name, payload in _replay_payload(result).items():
        write_json(target_dir / f"{name}.json", payload)
    write_json(target_dir / "conservation.json", result["conservation"])
    write_json(target_dir / "summary.json", result["summary"])
    combined_path = (
        Path(result_path)
        if result_path is not None
        else target_dir / "result.json"
    )
    write_json(combined_path, result)
    return result


def _parse_changes(values: list[str] | None) -> list[dict[str, Any]]:
    if not values:
        raise InputError(
            "adjustment requires --change tenant_id:field=value "
            "(field: borrow_limit or guarantee_min)"
        )
    changes: list[dict[str, Any]] = []
    for value in values:
        match = _CHANGE_PATTERN.match(value)
        if match is None:
            raise InputError(
                f"invalid --change {value!r}; expected tenant_id:field=value"
            )
        tenant_id, field, raw_value = match.groups()
        changes.append(
            {
                "tenant_id": tenant_id,
                "field": field,
                "value": int(raw_value),
            }
        )
    return changes


def _write_generated(seed: int, input_path: str, truth_path: str) -> dict[str, Any]:
    scenario = build_sample_scenario(seed)
    truth = build_truth(scenario)
    write_json(input_path, scenario)
    write_json(truth_path, truth)
    return truth


def _verify(
    input_path: str,
    truth_path: str,
    output_path: str,
) -> tuple[dict[str, Any], bool]:
    scenario = load_scenario(read_json(input_path))
    actual = ReplayEngine(scenario).run()
    truth = read_json(truth_path)
    expected = truth.get("result")
    if expected is None:
        raise InputError("truth file does not contain a result object")
    difference = first_json_difference(expected, actual)
    input_sha_match = (
        truth.get("input_sha256") == canonical_sha256(scenario.raw)
    )
    report = {
        "schema_version": 1,
        "scenario_id": scenario.scenario_id,
        "consistent": difference is None,
        "input_sha256_match": input_sha_match,
        "truth_input_sha256": truth.get("input_sha256"),
        "replay_input_sha256": scenario.input_sha256,
        "first_difference": difference,
        "truth_result_sha256": canonical_sha256(expected),
        "replay_result_sha256": canonical_sha256(actual),
    }
    write_json(output_path, report)
    return report, difference is None and input_sha_match


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m quota_kernel",
        description=(
            "Deterministic multi-tenant telemetry quota replay and verification"
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version="quota-kernel 1.0.0",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate",
        help="generate the fixed-seed sample input and analytic truth file",
    )
    generate.add_argument("--seed", type=int, default=20261129)
    generate.add_argument("--out", default=DEFAULT_INPUT)
    generate.add_argument("--truth", default=DEFAULT_TRUTH)

    replay = subparsers.add_parser(
        "replay",
        help="replay one input scenario and write deterministic JSON files",
    )
    replay.add_argument("--input", default=DEFAULT_INPUT)
    replay.add_argument("--out-dir", default=DEFAULT_REPLAY_DIR)
    replay.add_argument(
        "--result",
        default=None,
        help="combined result path; defaults to <out-dir>/result.json",
    )

    verify = subparsers.add_parser(
        "verify",
        help="compare a replay result field-for-field with the generated truth",
    )
    verify.add_argument("--input", default=DEFAULT_INPUT)
    verify.add_argument("--truth", default=DEFAULT_TRUTH)
    verify.add_argument("--out", default=DEFAULT_VERIFICATION)

    adjust = subparsers.add_parser(
        "adjust",
        help=(
            "recompute only the affected tenant/device-group component after "
            "quota declaration changes"
        ),
    )
    adjust.add_argument("--input", default=DEFAULT_INPUT)
    adjust.add_argument(
        "--change",
        action="append",
        default=None,
        help=(
            "tenant_id:field=value; field is borrow_limit or guarantee_min; "
            "may be repeated"
        ),
    )
    adjust.add_argument("--out", default=DEFAULT_ADJUSTMENT)

    demo = subparsers.add_parser(
        "demo",
        help="generate, replay, verify and run a sample local adjustment",
    )
    demo.add_argument("--seed", type=int, default=20261129)

    check = subparsers.add_parser(
        "check",
        help="alias for verify",
    )
    check.add_argument("--input", default=DEFAULT_INPUT)
    check.add_argument("--truth", default=DEFAULT_TRUTH)
    check.add_argument("--out", default=DEFAULT_VERIFICATION)
    return parser


def _run_command(args: argparse.Namespace) -> int:
    if args.command == "generate":
        truth = _write_generated(args.seed, args.out, args.truth)
        print(
            json.dumps(
                {
                    "scenario_id": truth["scenario_id"],
                    "seed": truth["seed"],
                    "input": args.out,
                    "truth": args.truth,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0

    if args.command == "replay":
        result = run_replay(args.input, args.out_dir, args.result)
        print(
            json.dumps(
                {
                    "scenario_id": result["scenario_id"],
                    "out_dir": args.out_dir,
                    "result": args.result
                    or str(Path(args.out_dir) / "result.json"),
                    "accounts": len(result["accounts"]),
                    "balanced": result["conservation"]["balanced"],
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0

    if args.command in {"verify", "check"}:
        report, consistent = _verify(args.input, args.truth, args.out)
        print(
            json.dumps(
                {
                    "scenario_id": report["scenario_id"],
                    "consistent": report["consistent"],
                    "input_sha256_match": report["input_sha256_match"],
                    "first_difference": report["first_difference"],
                    "report": args.out,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0 if consistent else 1

    if args.command == "adjust":
        scenario = read_json(args.input)
        changes = _parse_changes(args.change)
        report = run_incremental_adjustment(scenario, changes)
        write_json(args.out, report)
        consistent = report["full_recompute_comparison"]["consistent"]
        print(
            json.dumps(
                {
                    "scenario_id": report["scenario_id"],
                    "affected_tenants": report["affected_tenants"],
                    "unaffected_tenants": report["unaffected_tenants"],
                    "full_recompute_consistent": consistent,
                    "first_difference": report[
                        "full_recompute_comparison"
                    ]["first_difference"],
                    "output": args.out,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0 if consistent else 1

    if args.command == "demo":
        _write_generated(args.seed, DEFAULT_INPUT, DEFAULT_TRUTH)
        replay_result = run_replay(
            DEFAULT_INPUT,
            DEFAULT_REPLAY_DIR,
        )
        verify_report, consistent = _verify(
            DEFAULT_INPUT,
            DEFAULT_TRUTH,
            DEFAULT_VERIFICATION,
        )
        adjustment = run_incremental_adjustment(
            read_json(DEFAULT_INPUT),
            [
                {
                    "tenant_id": "tenant-b",
                    "field": "borrow_limit",
                    "value": 300,
                }
            ],
        )
        write_json(DEFAULT_ADJUSTMENT, adjustment)
        increment_consistent = adjustment["full_recompute_comparison"][
            "consistent"
        ]
        print(
            json.dumps(
                {
                    "scenario_id": replay_result["scenario_id"],
                    "replay_result": (
                        f"{DEFAULT_REPLAY_DIR}/result.json"
                    ),
                    "verification": DEFAULT_VERIFICATION,
                    "verify_consistent": consistent
                    and verify_report["input_sha256_match"],
                    "adjustment": DEFAULT_ADJUSTMENT,
                    "incremental_consistent": increment_consistent,
                    "affected_tenants": adjustment["affected_tenants"],
                    "balanced": replay_result["conservation"]["balanced"],
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0 if consistent and increment_consistent else 1

    raise InputError(f"unsupported command: {args.command}")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return _run_command(args)
    except (InputError, OSError, json.JSONDecodeError) as exc:
        print(f"quota-kernel: error: {exc}", file=sys.stderr)
        return 2
