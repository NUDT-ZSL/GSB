from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Sequence

from .diagnostics import filter_diagnostics
from .engine import run_analysis


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or (args and args[0].startswith("-")):
        args = ["run", *args]
    parser = _build_parser()
    parsed = parser.parse_args(args)
    if parsed.command == "run":
        return _run(parsed)
    if parsed.command == "diagnose":
        return _diagnose(parsed)
    parser.print_help()
    return 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clockwork-demo",
        description="机械钟轮系交互演示推演内核",
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser(
        "run", help="读取演示工程与修订条目，输出推演和诊断结果"
    )
    run_parser.add_argument("--project", required=True, help="演示工程 JSON")
    run_parser.add_argument(
        "--revisions", required=True, help="修订条目 JSON"
    )
    run_parser.add_argument(
        "--output-dir", default="results", help="结果目录（默认 results）"
    )

    diag_parser = subparsers.add_parser(
        "diagnose", help="按演示段和轴查询本地诊断结果"
    )
    diag_parser.add_argument(
        "--results-dir", default="results", help="包含 diagnostics.json 的目录"
    )
    diag_parser.add_argument("--segment", help="演示段 id，例如 S03")
    diag_parser.add_argument("--axis", help="轴 id，例如 axis_hour")
    diag_parser.add_argument(
        "--json", action="store_true", help="输出完整 JSON 而非简表"
    )
    return parser


def _run(args: argparse.Namespace) -> int:
    outcome = run_analysis(
        args.project,
        args.revisions,
        args.output_dir,
    )
    status = outcome["status"]
    consistency = outcome["consistency"]
    print(f"status: {status}")
    print(f"output_dir: {outcome['output_dir']}")
    print(f"consistency: {consistency['conclusion']}")
    if consistency.get("first_mismatch"):
        first = consistency["first_mismatch"]
        print(
            "first_mismatch: "
            f"{first['segment_id']} / {first['axis_id']} / {first['path']}"
        )
    if status == "REJECTED":
        for error in outcome["result"]["errors"]:
            path = f" @ {error['path']}" if error.get("path") else ""
            print(f"{error['code']}: {error['message']}{path}")
        return 2
    if status == "FAIL":
        return 1
    return 0


def _diagnose(args: argparse.Namespace) -> int:
    results_dir = Path(args.results_dir)
    diagnostics_path = results_dir / "diagnostics.json"
    result_path = results_dir / "clockwork_result.json"
    if not diagnostics_path.exists():
        print(f"diagnostics not found: {diagnostics_path}", file=sys.stderr)
        return 2
    diagnostics = json.loads(diagnostics_path.read_text(encoding="utf-8"))
    if diagnostics.get("status") == "REJECTED":
        print("diagnostics status: REJECTED", file=sys.stderr)
        for error in diagnostics.get("errors", []):
            print(
                f"{error['code']}: {error['message']}",
                file=sys.stderr,
            )
        return 2
    expected_hash = diagnostics.get("source", {}).get("result_sha256")
    if result_path.exists() and expected_hash:
        actual_hash = _sha256_file(result_path)
        if actual_hash != expected_hash:
            print(
                "diagnostics are stale: result sha256 does not match",
                file=sys.stderr,
            )
            return 2
    try:
        filtered = filter_diagnostics(
            diagnostics,
            segment_id=args.segment,
            axis_id=args.axis,
        )
    except KeyError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(filtered, ensure_ascii=False, indent=2))
    else:
        _print_diagnostic_summary(filtered)
    return 0


def _print_diagnostic_summary(filtered: dict) -> None:
    print(
        f"project: {filtered['project_id']}  "
        f"source_result_sha256: {filtered['source']['result_sha256']}"
    )
    if filtered.get("train_axis"):
        axis = filtered["train_axis"]
        print(
            f"axis: {axis['id']}  ratio={axis['cumulative_ratio']:.12g}  "
            f"nominal_rpm={axis['speed_rpm']:.12g}  {axis['direction']}"
        )
    for segment in filtered["segments"]:
        if "axis" in segment:
            axis = segment["axis"]
            print(
                f"[{segment['segment_id']}] running={segment['running']} "
                f"rpm={axis['speed_rpm']:.12g} "
                f"angle={axis['angle_after_deg']:.12g}deg "
                f"releases={segment['release_count']}"
            )
            cause = axis.get("cause_allocation")
            if cause:
                print(
                    "  deviation="
                    f"{cause['observable_deviation_deg']:.12g}deg "
                    f"closed={cause['closed']} "
                    "ranking="
                    + " > ".join(
                        f"{item['rank']}:{item['label']}"
                        for item in cause["cause_ranking"]
                    )
                )
        else:
            print(
                f"[{segment['segment_id']}] {segment['label']} "
                f"running={segment['running']} "
                f"releases={segment['release_count']}"
            )
            for axis_id, axis in segment["axes"].items():
                print(
                    f"  {axis_id}: ratio={axis['cumulative_ratio']:.12g} "
                    f"rpm={axis['speed_rpm']:.12g} "
                    f"angle={axis['angle_after_deg']:.12g}deg"
                )
    if not filtered["segments"]:
        print("no matching segments")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


if __name__ == "__main__":
    raise SystemExit(main())

