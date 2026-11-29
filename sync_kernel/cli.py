"""Command line interface for sample generation and verification."""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import random
import sys
from typing import Any

from .engine import _fingerprint, compare_summaries, verify_project
from .generator import DEFAULT_SEED, generate_sample, load_json
from .incremental import (
    apply_patch_sequence,
    compare_event_rows,
    verify_incremental,
)


def _write_json(path: str | Path, value: Any) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return output


def _load(path: str | Path) -> dict[str, Any]:
    return load_json(path)


def _print_verification_summary(report: dict[str, Any]) -> None:
    summary = report["summary"]
    print(f"project: {report['project_id']}")
    print(
        f"devices: {summary['accepted_devices']} accepted, "
        f"{summary['rejected_devices']} rejected"
    )
    for device in summary["devices"]:
        lock = device["lock"]
        triggers = device["triggers"]
        print(
            f"  {device['device_id']:<8} lock={lock['lock_rate']:.3f} "
            f"max_drift={lock['max_abs_drift_ms']:.1f}ms "
            f"triggers={triggers['fired']}/{triggers['expected']} "
            f"over={triggers['over_tolerance']} missing={triggers['missing']} "
            f"degrade={device['degradation']['total']}"
        )
    outcomes = summary["trigger_outcomes"]
    print(
        f"triggers: {outcomes['rows']} rows, {outcomes['on_time']} on-time, "
        f"{outcomes['over_tolerance']} over-tolerance, "
        f"{outcomes['missing']} missing"
    )
    print(
        f"degradation records: {report['degradation']['record_count']} "
        f"(duplicate continuations: "
        f"{report['degradation']['duplicate_continuations']})"
    )
    print(f"risks: {report['risks']['count']}")
    for risk in report["risks"]["items"][:10]:
        print(
            f"  #{risk['rank']} {risk['severity']:<8} "
            f"{risk['attribution']:<32} "
            f"{risk['device_id']}/{risk['event_id']} "
            f"offset={risk['offset_ms']}"
        )


def cmd_generate(args: argparse.Namespace) -> int:
    files = generate_sample(args.out, args.seed)
    for name, path in files.items():
        print(f"{name}: {path}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    project = _load(args.project)
    telemetry = _load(args.telemetry)
    report = verify_project(project, telemetry)
    if args.out:
        _write_json(args.out, report)
    if not args.quiet:
        _print_verification_summary(report)
        if args.out:
            print(f"report: {args.out}")
    return 0


def cmd_incremental(args: argparse.Namespace) -> int:
    project = _load(args.project)
    telemetry = _load(args.telemetry)
    patch_sequence = _load(args.patches)
    if args.baseline:
        baseline = _load(args.baseline)
    else:
        baseline = verify_project(project, telemetry)
    result = verify_incremental(project, telemetry, baseline, patch_sequence)
    if args.out:
        _write_json(args.out, result)
    closure = result["dependency_closure"]
    comparison = result["comparison"]
    print(
        f"patch order: {', '.join(result['patch_application'].get('applied_patch_ids', []))}"
    )
    print(
        f"affected windows: {', '.join(closure['affected_windows']) or '(none)'}"
    )
    print(
        f"recomputed: {result['recomputed']['rows']} rows across "
        f"{result['recomputed']['event_count']} events"
    )
    if comparison["consistent"]:
        print(
            f"incremental vs full: CONSISTENT "
            f"({comparison['compared_rows']} rows)"
        )
    else:
        divergence = comparison["first_divergence"]
        print(
            "incremental vs full: DIVERGED first at "
            f"{divergence['event_id']}/{divergence['device_id']} "
            f"field={divergence['field']}"
        )
    if args.out:
        print(f"report: {args.out}")
    return 0 if comparison["consistent"] else 1


def _shuffled_telemetry(telemetry: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
    rng = random.Random(99173)
    shuffled = deepcopy(telemetry)
    rng.shuffle(shuffled["reports"])
    rng.shuffle(shuffled["triggers"])
    shuffled_project = deepcopy(project)
    rng.shuffle(shuffled_project["master"]["stream"])
    return {"telemetry": shuffled, "project": shuffled_project}


def _without_patch_metadata(project: dict[str, Any]) -> dict[str, Any]:
    cleaned = deepcopy(project)
    cleaned.pop("_applied_patch_metadata", None)
    return cleaned


def _tamper_first_divergence_check(
    full_report: dict[str, Any],
) -> dict[str, Any]:
    rows = deepcopy(full_report["trigger_offsets"])
    if not rows:
        return {"performed": False, "reason": "no trigger rows"}
    target = sorted(
        rows,
        key=lambda row: (row["expected_ms"], row["event_id"], row["device_id"]),
    )[2]
    for row in rows:
        if row["event_id"] == target["event_id"] and row["device_id"] == target["device_id"]:
            row["offset_ms"] = round(float(row["offset_ms"] or 0.0) + 999.0, 3)
            break
    comparison = compare_event_rows(rows, full_report["trigger_offsets"])
    divergence = comparison["first_divergence"]
    located = (
        divergence is not None
        and divergence["event_id"] == target["event_id"]
        and divergence["device_id"] == target["device_id"]
        and divergence["field"] == "offset_ms"
    )
    return {
        "performed": True,
        "expected_event_id": target["event_id"],
        "expected_device_id": target["device_id"],
        "located_correctly": located,
        "divergence": divergence,
    }


def cmd_selfcheck(args: argparse.Namespace) -> int:
    out = Path(args.out)
    files = generate_sample(out, args.seed)
    project = _load(files["project"])
    telemetry = _load(files["telemetry"])
    patch_sequence = _load(files["patches"])
    baseline = verify_project(project, telemetry)
    _write_json(out / "verification-report.json", baseline)

    shuffling = _shuffled_telemetry(telemetry, project)
    replay_report = verify_project(shuffling["project"], shuffling["telemetry"])
    replay_equal = compare_summaries(baseline, replay_report)
    traces_equal = (
        json.dumps(baseline["lock_traces"], sort_keys=True)
        == json.dumps(replay_report["lock_traces"], sort_keys=True)
    )
    triggers_equal = (
        json.dumps(baseline["trigger_offsets"], sort_keys=True)
        == json.dumps(replay_report["trigger_offsets"], sort_keys=True)
    )
    _write_json(out / "replay-report.json", replay_report)

    forward_project = apply_patch_sequence(project, patch_sequence["patches"])
    reverse_patches = list(reversed(deepcopy(patch_sequence["patches"])))
    reverse_project = apply_patch_sequence(project, reverse_patches)
    patch_order_equal = _fingerprint(
        _without_patch_metadata(forward_project)
    ) == _fingerprint(_without_patch_metadata(reverse_project))

    incremental = verify_incremental(
        project,
        telemetry,
        baseline,
        patch_sequence,
    )
    reverse_incremental = verify_incremental(
        project,
        telemetry,
        baseline,
        reverse_patches,
    )
    patch_summary_equal = json.dumps(
        incremental["updated_summary"], sort_keys=True
    ) == json.dumps(reverse_incremental["updated_summary"], sort_keys=True)
    _write_json(out / "incremental-report.json", incremental)
    tamper_check = _tamper_first_divergence_check(
        verify_project(_without_patch_metadata(forward_project), telemetry)
    )

    checks = {
        "telemetry_replay_summary_equal": replay_equal,
        "telemetry_replay_lock_traces_equal": traces_equal,
        "telemetry_replay_trigger_rows_equal": triggers_equal,
        "patch_sequence_order_independent": patch_order_equal,
        "patch_sequence_summary_equal": patch_summary_equal,
        "incremental_matches_full": incremental["comparison"]["consistent"],
        "first_divergence_locator_correct": tamper_check["located_correctly"],
        "no_duplicate_continuations": (
            baseline["invariants"]["duplicate_continuation_count"] == 0
        ),
        "all_traces_sorted": baseline["invariants"][
            "all_accepted_devices_have_sorted_traces"
        ],
    }
    result = {
        "schema_version": 1,
        "seed": args.seed,
        "project_id": baseline["project_id"],
        "checks": checks,
        "all_passed": all(checks.values()),
        "baseline_summary": baseline["summary"],
        "baseline_fingerprint": baseline["result_fingerprint"],
        "replay_fingerprint": replay_report["result_fingerprint"],
        "incremental": {
            "affected_windows": incremental["dependency_closure"]["affected_windows"],
            "comparison": incremental["comparison"],
            "reverse_order_summary_equal": patch_summary_equal,
        },
        "first_divergence_locator_test": tamper_check,
    }
    _write_json(out / "selfcheck.json", result)
    for name, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    print(f"selfcheck: {'PASS' if result['all_passed'] else 'FAIL'}")
    print(f"artifacts: {out}")
    return 0 if result["all_passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sync-kernel",
        description=(
            "Deterministic theatre timecode synchronisation verification kernel"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="write deterministic project/telemetry samples"
    )
    generate.add_argument("--out", default="samples/generated")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.set_defaults(func=cmd_generate)

    verify = subparsers.add_parser(
        "verify", help="normalize and verify one project replay"
    )
    verify.add_argument("--project", required=True)
    verify.add_argument("--telemetry", required=True)
    verify.add_argument("--out", default="")
    verify.add_argument("--quiet", action="store_true")
    verify.set_defaults(func=cmd_verify)

    incremental = subparsers.add_parser(
        "incremental",
        help="apply a patch sequence and compare incremental/full trigger rows",
    )
    incremental.add_argument("--project", required=True)
    incremental.add_argument("--telemetry", required=True)
    incremental.add_argument("--baseline", default="")
    incremental.add_argument("--patches", required=True)
    incremental.add_argument("--out", default="")
    incremental.set_defaults(func=cmd_incremental)

    selfcheck = subparsers.add_parser(
        "selfcheck",
        help="generate fixtures and run replay, ordering and incremental checks",
    )
    selfcheck.add_argument("--out", default="samples/generated")
    selfcheck.add_argument("--seed", type=int, default=DEFAULT_SEED)
    selfcheck.set_defaults(func=cmd_selfcheck)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
