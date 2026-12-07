"""Command-line interface for the offline timelapse edit kernel."""

from __future__ import annotations

import argparse
import json
from typing import Any, Iterable

from . import config
from .generator import generate_presets
from .ledger import (
    inspect_frame,
    read_drift_frames,
    read_ledger,
    regenerate_range,
)
from .pipeline import run_edit
from .verify import compare_runs, verify_run


def _parse_int_list(values: Iterable[str] | None) -> list[int] | None:
    if values is None:
        return None
    out: list[int] = []
    for value in values:
        for part in str(value).split(","):
            part = part.strip()
            if part:
                out.append(int(part))
    return out


def _pretty(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _print_json(value: Any) -> None:
    print(_pretty(value))


def _cmd_generate(args: argparse.Namespace) -> int:
    names = (
        ["slow", "fast", "alignment_broken"]
        if args.scenario == "all"
        else [args.scenario]
    )
    outputs = generate_presets(
        args.out,
        names,
        seed=args.seed,
        overwrite=args.overwrite,
        frames=args.frames,
        width=args.width,
        height=args.height,
        drop_masks=_parse_int_list(args.drop_mask),
        duplicate_timestamps=_parse_int_list(args.duplicate_timestamp),
        anomaly_frames=_parse_int_list(args.anomaly_frames),
    )
    for path in outputs:
        print(f"generated {path}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    out = run_edit(
        args.data,
        args.out,
        seed=args.seed,
        growth_mode=args.growth,
        band=args.band,
        overwrite=args.overwrite,
    )
    ledger = read_ledger(out)
    print(f"run written to {out}")
    print(
        "frames={frames_total} edited={editable_frames} skipped={skipped_frames} "
        "drift={drift_frames} growth={growth_class} seed={seed}".format(
            frames_total=ledger["dataset"]["frames_total"],
            editable_frames=ledger["run"]["editable_frames"],
            skipped_frames=ledger["run"]["skipped_frames"],
            drift_frames=ledger["run"]["drift_frames"],
            growth_class=ledger["run"]["growth"]["class"],
            seed=ledger["run"]["seed"],
        )
    )
    print(
        "fidelity mean={mean_fidelity} max={max_fidelity} "
        "flow_smoothness mean={mean_flow_smoothness}".format(
            **ledger["summary"]
        )
    )
    return 0


def _format_coords(coords: list[list[int]], limit: int = 8) -> str:
    if not coords:
        return "[]"
    shown = ", ".join(f"({x},{y})" for x, y in coords[:limit])
    suffix = f" ... (+{len(coords) - limit})" if len(coords) > limit else ""
    return f"[{shown}{suffix}]"


def _cmd_inspect(args: argparse.Namespace) -> int:
    payload = inspect_frame(args.run, args.frame)
    if args.json:
        _print_json(payload)
        return 0
    print(
        f"frame {payload['frame_number']} {payload['frame_id']} "
        f"status={payload['status']}"
    )
    if payload["status"] == "skipped":
        print(f"reasons: {payload['reasons']}")
        return 0
    print(
        f"fidelity={payload['fidelity']} outside_exact={payload['outside_exact']} "
        f"drift={payload['drift']['flagged']} reasons={payload['drift']['reasons']}"
    )
    basis = payload["drift"]["basis"]
    for key in (
        "boundary_displacement_px",
        "boundary_displacement_mean_px",
        "flow_inconsistency_px",
        "flicker_pixels",
        "flow_smoothness",
        "area_growth_ratio",
    ):
        if key in basis:
            print(f"{key}: {basis[key]}")
    print(
        "thresholds: "
        + json.dumps(basis.get("thresholds", {}), ensure_ascii=False, sort_keys=True)
    )
    print(f"boundary_coords: {_format_coords(payload['drift']['boundary_coords'])}")
    print(f"flicker_coords: {_format_coords(payload['drift']['flicker_coords'])}")
    print(f"step_log: {payload['refs']['step_log']}")
    return 0


def _cmd_drift(args: argparse.Namespace) -> int:
    frames = read_drift_frames(args.run)
    if args.json:
        _print_json(frames)
        return 0
    if not frames:
        print("no drift frames")
        return 0
    for item in frames:
        basis = item["basis"]
        print(
            f"{item['frame_id']} frame_number={item['frame_number']} "
            f"reasons={','.join(item['reasons'])} fidelity={item['fidelity']} "
            f"disp={basis.get('boundary_displacement_px')} "
            f"flow={basis.get('flow_inconsistency_px')} "
            f"flicker={basis.get('flicker_pixels')}"
        )
        print(f"  boundary={_format_coords(item['boundary_coords'])}")
        print(f"  flicker={_format_coords(item['flicker_coords'])}")
    return 0


def _cmd_regen(args: argparse.Namespace) -> int:
    result = regenerate_range(
        args.run,
        args.start,
        args.end,
        data_dir=args.data,
        overwrite=True,
    )
    if args.json:
        _print_json(result)
        return 0
    print(
        f"regenerated frames {args.start}..{args.end} "
        f"all_match_original={result['all_match_original']}"
    )
    for item in result["frames"]:
        print(
            f"  {item['frame_id']}: status={item['status']} "
            f"fidelity={item.get('fidelity')} "
            f"matches_original={item.get('matches_original')} "
            f"matches_step_log={item.get('matches_original_step_log')}"
        )
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    report = verify_run(args.run, args.data)
    if args.json:
        _print_json(report)
        return 0 if report["pass"] else 1
    print(
        f"verify {args.run}: pass={report['pass']} "
        f"frames_checked={report['frames_checked']}"
    )
    if report["failures"]:
        for failure in report["failures"]:
            print(f"  FAIL {failure['frame_id']}: {failure['checks']}")
        return 1
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    report = compare_runs(args.a, args.b)
    if args.json:
        _print_json(report)
        return 0 if report["identical"] else 1
    print(
        f"compare: identical={report['identical']} "
        f"matched={report['matched_files']} "
        f"only_a={len(report['only_in_a'])} only_b={len(report['only_in_b'])} "
        f"differing={len(report['differing'])}"
    )
    for item in report["differing"][:20]:
        print(f"  DIFF {item['file']}")
    for rel in report["only_in_a"][:20]:
        print(f"  ONLY-A {rel}")
    for rel in report["only_in_b"][:20]:
        print(f"  ONLY-B {rel}")
    return 0 if report["identical"] else 1


def _cmd_selftest(args: argparse.Namespace) -> int:
    from .selftest import run_selftest

    report = run_selftest(args.work)
    if args.json:
        _print_json(report)
        return 0 if report["pass"] else 1
    print(
        f"selftest: pass={report['pass']} work={report['work_dir']}"
    )
    for name, result in report["runs"].items():
        print(
            f"  {name}: growth={result['growth']} drift={result['drift_frames']} "
            f"verify={result['verify_pass']} compare={result['compare_identical']}"
        )
    if report.get("errors"):
        for error in report["errors"]:
            print(f"  ERROR {error}")
    return 0 if report["pass"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tomato_edit",
        description=(
            "Deterministic offline tomato timelapse edit / drift-detection kernel"
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("generate", help="generate deterministic greenhouse datasets")
    p.add_argument("--out", default="data", help="output directory (default: data)")
    p.add_argument(
        "--scenario",
        choices=["all", "slow", "fast", "alignment_broken"],
        default="all",
    )
    p.add_argument("--seed", type=int, default=20261208)
    p.add_argument("--frames", type=int, default=None)
    p.add_argument("--width", type=int, default=None)
    p.add_argument("--height", type=int, default=None)
    p.add_argument("--drop-mask", action="append", default=None)
    p.add_argument("--duplicate-timestamp", action="append", default=None)
    p.add_argument("--anomaly-frames", action="append", default=None)
    p.add_argument("--overwrite", action="store_true")
    p.set_defaults(func=_cmd_generate)

    p = sub.add_parser("run", help="align, edit, detect drift and write ledger")
    p.add_argument("--data", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--growth", choices=["auto", "slow", "fast"], default="auto")
    p.add_argument("--band", type=int, default=config.BOUNDARY_BAND)
    p.add_argument("--overwrite", action="store_true")
    p.set_defaults(func=_cmd_run)

    p = sub.add_parser("inspect", help="read a frame record by frame number/id")
    p.add_argument("--run", required=True)
    p.add_argument("--frame", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_inspect)

    p = sub.add_parser("drift", help="list drift frames and boundary positions")
    p.add_argument("--run", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_drift)

    p = sub.add_parser("regen", help="regenerate only a frame range")
    p.add_argument("--run", required=True)
    p.add_argument("--start", type=int, required=True)
    p.add_argument("--end", type=int, required=True)
    p.add_argument("--data", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_regen)

    p = sub.add_parser("verify", help="verify against generator ground truth")
    p.add_argument("--run", required=True)
    p.add_argument("--data", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_verify)

    p = sub.add_parser("compare", help="byte-compare two deterministic runs")
    p.add_argument("--a", required=True)
    p.add_argument("--b", required=True)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_compare)

    p = sub.add_parser("selftest", help="run built-in acceptance smoke test")
    p.add_argument("--work", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
