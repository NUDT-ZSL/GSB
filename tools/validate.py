#!/usr/bin/env python3
from __future__ import annotations

import argparse
import filecmp
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reference import build_reference, load_jsonl  # noqa: E402


def deep_diffs(expected, actual, path: str = "$", limit: int = 30) -> list[str]:
    differences: list[str] = []

    def visit(wanted, got, current: str) -> None:
        if len(differences) >= limit:
            return
        if type(wanted) is not type(got):
            differences.append(f"{current}: expected {type(wanted).__name__} {wanted!r}, got {type(got).__name__} {got!r}")
            return
        if isinstance(wanted, dict):
            if set(wanted) != set(got):
                missing = sorted(set(wanted) - set(got))
                extra = sorted(set(got) - set(wanted))
                if missing:
                    differences.append(f"{current}: missing keys {missing}")
                if extra:
                    differences.append(f"{current}: extra keys {extra}")
            for key in sorted(set(wanted) & set(got), key=str):
                visit(wanted[key], got[key], f"{current}.{key}")
        elif isinstance(wanted, list):
            if len(wanted) != len(got):
                differences.append(f"{current}: list length expected {len(wanted)}, got {len(got)}")
            for index, (wanted_item, got_item) in enumerate(zip(wanted, got)):
                visit(wanted_item, got_item, f"{current}[{index}]")
        elif wanted != got:
            differences.append(f"{current}: expected {wanted!r}, got {got!r}")

    visit(expected, actual, path)
    return differences


def run_kernel(binary: str, input_path: str, result_path: Path,
               ledger: str | None = None) -> dict:
    command = [binary, "process", "--input", input_path, "--result", str(result_path)]
    if ledger:
        command.extend(["--ledger", ledger])
    completed = subprocess.run(command, text=True, capture_output=True, timeout=120)
    if completed.returncode != 0:
        raise RuntimeError(f"kernel failed for {input_path}: {completed.stderr}\n{completed.stdout}")
    return json.loads(result_path.read_text(encoding="utf-8"))


def validate_batch(binary: str, input_path: str, result_path: Path,
                   ledger: str | None = None) -> dict:
    expected = build_reference(load_jsonl(input_path))
    actual = run_kernel(binary, input_path, result_path, ledger)
    diffs = deep_diffs(expected, actual)

    expected_by_event = {item["event_id"]: item for item in expected["fragments"]}
    actual_by_event = {item["event_id"]: item for item in actual["fragments"]}
    fragment_difference_count = 0
    for event_id, expected_fragment in expected_by_event.items():
        actual_fragment = actual_by_event.get(event_id)
        if actual_fragment is None or deep_diffs(expected_fragment, actual_fragment,
                                                 f"fragment.{event_id}", limit=1):
            fragment_difference_count += 1

    special_order_errors = 0
    special_attribution_errors = 0
    special_samples = 0
    for event_id, expected_fragment in expected_by_event.items():
        reasons = set(expected_fragment.get("review_reasons", []))
        is_tie = "same_timecode_tie" in reasons
        is_boundary = expected_fragment.get("boundary_role") in ("head", "middle", "tail")
        if not (is_tie or is_boundary):
            continue
        special_samples += 1
        actual_fragment = actual_by_event.get(event_id, {})
        if actual_fragment.get("group_id") != expected_fragment["group_id"]:
            special_attribution_errors += 1
        if (actual_fragment.get("group_rank") != expected_fragment["group_rank"] or
                actual_fragment.get("group_order") != expected_fragment["group_order"] or
                actual_fragment.get("lane_rank") != expected_fragment["lane_rank"]):
            special_order_errors += 1

    return {
        "input": input_path,
        "events": expected["input_events"],
        "fragments": expected["fragment_count"],
        "groups": expected["group_count"],
        "difference_count": len(diffs),
        "fragment_difference_count": fragment_difference_count,
        "special_samples": special_samples,
        "special_order_errors": special_order_errors,
        "special_attribution_errors": special_attribution_errors,
        "diffs": diffs,
    }


def validate_ledger(binary: str, batch: str, ledger: Path, result_path: Path) -> dict:
    if ledger.exists():
        ledger.unlink()
    result = run_kernel(binary, batch, result_path, str(ledger))
    completed = subprocess.run(
        [binary, "ledger-read", "--ledger", str(ledger), "--type", "fragment"],
        text=True, capture_output=True, timeout=60, check=True)
    ledger_fragments = {}
    for line in completed.stdout.splitlines():
        envelope = json.loads(line)
        fragment = envelope["fragment"]
        ledger_fragments[fragment["event_id"]] = fragment

    mismatches = 0
    for fragment in result["fragments"]:
        read_back = ledger_fragments.get(fragment["event_id"])
        if read_back is None or deep_diffs(fragment, read_back,
                                           f"ledger.{fragment['event_id']}", limit=1):
            mismatches += 1

    event_completed = subprocess.run(
        [binary, "ledger-read", "--ledger", str(ledger), "--type", "event"],
        text=True, capture_output=True, timeout=60, check=True)
    event_records = [json.loads(line) for line in event_completed.stdout.splitlines() if line.strip()]
    return {
        "ledger": str(ledger),
        "fragment_records": len(ledger_fragments),
        "event_records": len(event_records),
        "result_fragments": len(result["fragments"]),
        "readback_mismatches": mismatches,
    }


def validate_repeat(binary: str, batch: str, first: Path, second: Path) -> dict:
    run_kernel(binary, batch, first)
    run_kernel(binary, batch, second)
    same_bytes = filecmp.cmp(first, second, shallow=False)
    first_json = json.loads(first.read_text(encoding="utf-8"))
    second_json = json.loads(second.read_text(encoding="utf-8"))
    same_fields = first_json == second_json
    return {"batch": batch, "byte_identical": same_bytes, "json_identical": same_fields}


def read_manifest(path: str) -> list[str]:
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            rows.append(line)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", action="append", default=[])
    parser.add_argument("--input", action="append", default=[])
    parser.add_argument("--binary", default="build/ttsubtitle")
    parser.add_argument("--workdir", type=Path, default=Path("reports/validation"))
    parser.add_argument("--ledger-check")
    parser.add_argument("--ledger", type=Path, default=Path("reports/acceptance/ledger.jsonl"))
    parser.add_argument("--repeat")
    args = parser.parse_args()

    args.workdir.mkdir(parents=True, exist_ok=True)
    batches = list(args.input)
    for manifest in args.manifest:
        batches.extend(read_manifest(manifest))

    summaries = []
    total_fragment_differences = 0
    total_special_order_errors = 0
    total_special_attribution_errors = 0
    total_special_samples = 0
    total_fragments = 0
    for index, batch in enumerate(batches):
        result_path = args.workdir / "current-result.json"
        summary = validate_batch(args.binary, batch, result_path)
        summaries.append(summary)
        total_fragment_differences += summary["fragment_difference_count"]
        total_special_order_errors += summary["special_order_errors"]
        total_special_attribution_errors += summary["special_attribution_errors"]
        total_special_samples += summary["special_samples"]
        total_fragments += summary["fragments"]
        if summary["difference_count"] or summary["fragment_difference_count"]:
            print(f"MISMATCH {batch}: {summary['diffs'][:3]}", file=sys.stderr)
            if len([s for s in summaries if s["difference_count"]]) >= 5:
                break
        try:
            result_path.unlink()
        except FileNotFoundError:
            pass

    ledger_report = None
    if args.ledger_check:
        ledger_report = validate_ledger(
            args.binary, args.ledger_check, args.ledger,
            args.workdir / "ledger-check-result.json")
        print("ledger:", json.dumps(ledger_report, ensure_ascii=False))

    repeat_report = None
    if args.repeat:
        repeat_report = validate_repeat(
            args.binary, args.repeat,
            args.workdir / "repeat-a.json", args.workdir / "repeat-b.json")
        print("repeat:", json.dumps(repeat_report, ensure_ascii=False))

    report = {
        "batches": len(summaries),
        "total_fragments": total_fragments,
        "fragment_difference_count": total_fragment_differences,
        "special_samples": total_special_samples,
        "special_order_errors": total_special_order_errors,
        "special_attribution_errors": total_special_attribution_errors,
        "ledger": ledger_report,
        "repeat": repeat_report,
        "failed_batches": [s["input"] for s in summaries
                           if s["difference_count"] or s["fragment_difference_count"]],
        "first_differences": [
            {"input": s["input"], "diffs": s["diffs"]}
            for s in summaries if s["diffs"]
        ][:20],
    }
    report_path = args.workdir / "correctness-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "first_differences"},
                     ensure_ascii=False, indent=2))
    ok = (total_fragment_differences == 0 and
          total_special_order_errors == 0 and
          total_special_attribution_errors == 0 and
          not report["failed_batches"] and
          (not ledger_report or ledger_report["readback_mismatches"] == 0) and
          (not repeat_report or repeat_report["json_identical"]))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
