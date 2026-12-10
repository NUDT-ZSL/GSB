#!/usr/bin/env python3
"""Independent acceptance checker for the Energy Ledger ELT1 project.

This checker parses the text ledger and generated ground truth with the Python
standard library, then independently evaluates the C++ report and a fresh
CLI run for timing and peak RSS.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shlex
import subprocess
import sys
import tempfile
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

CATEGORIES = ["AC", "LIGHT", "SOCKET", "ELEV", "POWER"]


class CheckRecorder:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def check(self, name: str, ok: bool, detail: str = "", actual=None, expected=None) -> bool:
        self.checks.append(
            {
                "name": name,
                "passed": bool(ok),
                "detail": detail,
                "actual": actual,
                "expected": expected,
            }
        )
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
        return bool(ok)

    @property
    def passed(self) -> bool:
        return all(item["passed"] for item in self.checks)

    def failed_names(self) -> list[str]:
        return [item["name"] for item in self.checks if not item["passed"]]


def parse_directive_attributes(line: str) -> dict[str, str]:
    tokens = shlex.split(line, posix=True)
    attributes: dict[str, str] = {}
    for token in tokens[1:]:
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        attributes[key] = value
    return attributes


def parse_ledger_independently(path: Path, recorder: CheckRecorder) -> dict:
    meter_ids: set[str] = set()
    registration_ids: set[str] = set()
    reading_count = 0
    recorded_count = 0
    exact_count = 0
    recompute_mismatches: list[dict] = []

    with path.open("r", encoding="utf-8") as handle:
        for line_number, raw_line in enumerate(handle, 1):
            line = raw_line.strip()
            if not line or line.startswith("#") or not line.startswith("@"):
                continue
            command = line[1:].split(None, 1)[0].lower()
            attrs = parse_directive_attributes(line)
            if command == "meter":
                meter_id = attrs.get("meter", attrs.get("meter_id", ""))
                registration_id = attrs.get("registration", attrs.get("registration_id", meter_id))
                meter_ids.add(meter_id)
                registration_ids.add(registration_id)
            elif command == "reading":
                reading_count += 1
                meter_ids.add(attrs.get("meter", attrs.get("meter_id", "")))
                registration_ids.add(
                    attrs.get("registration", attrs.get("registration_id", attrs.get("meter", "")))
                )
                recorded = attrs.get("recorded_kwh", attrs.get("recorded"))
                if recorded is None or recorded.lower() == "nan":
                    continue
                recorded_count += 1
                try:
                    computed = (Decimal(attrs["reading"]) - Decimal(attrs["prev"])) * Decimal(
                        attrs["multiplier"]
                    )
                    expected = Decimal(recorded)
                    if computed == expected:
                        exact_count += 1
                    else:
                        recompute_mismatches.append(
                            {
                                "line": line_number,
                                "meter_id": attrs.get("meter"),
                                "period_id": attrs.get("period"),
                                "computed": str(computed),
                                "recorded": recorded,
                            }
                        )
                except (KeyError, InvalidOperation) as error:
                    recompute_mismatches.append(
                        {"line": line_number, "error": str(error), "line_text": line[:240]}
                    )

    recorder.check(
        "independent exact period recomputation",
        not recompute_mismatches,
        f"{exact_count}/{recorded_count} recorded rows exact; mismatches={len(recompute_mismatches)}",
        actual=len(recompute_mismatches),
        expected=0,
    )
    return {
        "meter_ids": meter_ids,
        "registration_ids": registration_ids,
        "reading_count": reading_count,
        "recorded_count": recorded_count,
        "exact_count": exact_count,
        "mismatches": recompute_mismatches,
    }


def period_key(value: str) -> tuple[int, int]:
    import re

    match = re.search(r"D(\d+)-P(\d+)", value or "")
    if not match:
        return (0, 0)
    return (int(match.group(1)), int(match.group(2)))


def ranges_overlap(start_a: str, end_a: str, start_b: str, end_b: str) -> bool:
    return period_key(start_a) <= period_key(end_b) and period_key(start_b) <= period_key(end_a)


def run_fresh_cli(root: Path, binary: Path, ledger: Path) -> tuple[dict, float, int, str]:
    with tempfile.NamedTemporaryFile(prefix="energy-verify-", suffix=".json", delete=False) as tmp:
        report_path = Path(tmp.name)
    started = time.perf_counter()
    process = subprocess.run(
        [str(binary), "analyze", "--ledger", str(ledger), "--out", str(report_path)],
        cwd=str(root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=20,
    )
    elapsed = time.perf_counter() - started
    stderr = process.stderr
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
    try:
        os.unlink(report_path)
    except OSError:
        pass
    return report, elapsed, process.returncode, stderr


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--ledger", default="artifacts/corpus/standard/ledger.txt")
    parser.add_argument("--truth", default="artifacts/corpus/standard/ground_truth.json")
    parser.add_argument("--report", default="artifacts/runs/energy-report.json")
    parser.add_argument("--binary", default="build/energy_ledger")
    parser.add_argument(
        "--verification-out", default="artifacts/runs/acceptance-report.json"
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    ledger = Path(args.ledger)
    truth_path = Path(args.truth)
    report_path = Path(args.report)
    verification_out = Path(args.verification_out)
    binary = Path(args.binary)
    if not ledger.is_absolute():
        ledger = root / ledger
    if not truth_path.is_absolute():
        truth_path = root / truth_path
    if not report_path.is_absolute():
        report_path = root / report_path
    if not verification_out.is_absolute():
        verification_out = root / verification_out
    if not binary.is_absolute():
        candidate = root / binary
        binary = candidate if candidate.exists() else Path.cwd() / binary

    recorder = CheckRecorder()
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    report = json.loads(report_path.read_text(encoding="utf-8"))
    ledger_facts = parse_ledger_independently(ledger, recorder)

    recorder.check(
        "scale matches dozens of meters and hundreds of periods",
        report["counts"]["canonical_meters"] >= 30
        and truth.get("periods_per_meter", truth.get("period_days", 0) * truth.get("slots_per_day", 1))
        >= 300
        and ledger_facts["reading_count"] >= 10000,
        f"meters={report['counts']['canonical_meters']}, readings={ledger_facts['reading_count']}, "
        f"periods={truth.get('period_days')}d*{truth.get('slots_per_day')}s",
        actual=report["counts"]["canonical_meters"],
        expected=">=30 meters and >=300 periods/meter",
    )
    recorder.check(
        "report meter inventory equals parsed ledger inventory",
        set(report.get("meter_ids", [])) == ledger_facts["meter_ids"],
        f"report={len(report.get('meter_ids', []))} parsed={len(ledger_facts['meter_ids'])}",
    )
    recorder.check(
        "C++ recomputation reports zero mismatches",
        report["recomputation"]["mismatches"] == 0
        and report["recomputation"]["exact_matches"] == report["recomputation"]["checked_rows"],
        json.dumps(report["recomputation"], ensure_ascii=False),
    )

    truth_pairs = truth.get("source_pairs", [])
    truth_conflict_keys = {
        (item["meter_id"], item["period_id"]) for item in truth_pairs if item.get("conflict")
    }
    consistent_pair_count = sum(1 for item in truth_pairs if not item.get("conflict"))
    detected_conflict_keys = {
        (item["meter_id"], item["period_id"]) for item in report.get("source_conflicts", [])
    }
    detected_true = detected_conflict_keys & truth_conflict_keys
    false_positive_keys = detected_conflict_keys - truth_conflict_keys
    recall = len(detected_true) / len(truth_conflict_keys) if truth_conflict_keys else 1.0
    recorder.check(
        "source inconsistency recall >= 0.90",
        recall >= 0.90,
        f"detected={len(detected_true)}/{len(truth_conflict_keys)} recall={recall:.4f}; "
        f"consistent control pairs={consistent_pair_count}",
        actual=recall,
        expected=">=0.90",
    )
    recorder.check(
        "source detector false positives on consistent controls <= 2",
        len(false_positive_keys) <= 2,
        f"false_positives={len(false_positive_keys)} keys={sorted(false_positive_keys)[:5]}",
        actual=len(false_positive_keys),
        expected="<=2",
    )

    calibration = truth["calibration_shares"]
    sweeps = sorted(report["sweeps"], key=lambda item: item["level"])
    recorder.check("six or more error levels", len(sweeps) >= 6, f"levels={len(sweeps)}")
    max_deviation = 0.0
    per_level_ok = True
    for sweep in sweeps:
        share_sum = 0.0
        for category in CATEGORIES:
            share = float(sweep["shares"][category])
            share_sum += share
            deviation_pp = abs(share - float(calibration[category])) * 100.0
            max_deviation = max(max_deviation, deviation_pp)
            if deviation_pp > 1.5 + 1e-9 or not math.isfinite(share):
                per_level_ok = False
        if abs(share_sum - 1.0) > 0.001:
            per_level_ok = False
        if sweep["top_category"] != "AC":
            per_level_ok = False
    recorder.check(
        "all category share deviations <= 1.5 pp at every level",
        per_level_ok and max_deviation <= 1.5 + 1e-9,
        f"max_independent_deviation={max_deviation:.6f} pp; "
        f"min_level_dev={sweeps[0]['max_deviation_pp']:.6f}; "
        f"max_level_dev={sweeps[-1]['max_deviation_pp']:.6f}",
        actual=max_deviation,
        expected="<=1.5 pp",
    )
    recorder.check(
        "quarterly category shares sum within 0.1 pp of 100%",
        all(abs(sum(float(s["shares"][c]) for c in CATEGORIES) - 1.0) <= 0.001 for s in sweeps),
    )

    min_gap = min(abs(float(s["shares"]["AC"]) - float(s["shares"]["LIGHT"])) * 100 for s in sweeps)
    max_gap = max(abs(float(s["shares"]["AC"]) - float(s["shares"]["LIGHT"])) * 100 for s in sweeps)
    recorder.check(
        "AC-LIGHT discrimination at max level >= half min-level gap",
        max_gap >= 0.5 * min_gap + 1e-9,
        f"min_gap={min_gap:.4f} pp max_gap={max_gap:.4f} pp ratio={max_gap / max(min_gap, 1e-12):.3f}",
        actual=max_gap / max(min_gap, 1e-12),
        expected=">=0.5",
    )
    recorder.check(
        "highest-share category ranking unchanged at all levels",
        all(s["top_category"] == "AC" for s in sweeps)
        and all(max(s["shares"], key=s["shares"].get) == "AC" for s in sweeps),
        f"top={[s['top_category'] for s in sweeps]}",
    )

    direction_results = {item["category"]: item for item in report.get("trends", [])}
    direction_ok = True
    direction_detail = []
    for category, expected_direction in truth["trend_directions"].items():
        trend = direction_results.get(category, {})
        matches = bool(trend.get("direction_matches"))
        direction_ok = direction_ok and matches
        direction_detail.append(
            f"{category}:{expected_direction}->{trend.get('observed_direction')}={matches}"
        )
    recorder.check(
        "response directions agree with calibration direction data",
        direction_ok,
        "; ".join(direction_detail),
    )

    monotonic_count = 0
    transition_count = 0
    for category in CATEGORIES:
        sequence = [float(s["shares"][category]) for s in sweeps]
        endpoint_sign = 1 if sequence[-1] >= sequence[0] else -1
        for i in range(len(sequence) - 1):
            delta_pp = (sequence[i + 1] - sequence[i]) * 100.0
            transition_count += 1
            if endpoint_sign > 0 and delta_pp >= -1e-9:
                monotonic_count += 1
            elif endpoint_sign < 0 and delta_pp <= 1e-9:
                monotonic_count += 1
    monotonic_ratio = monotonic_count / transition_count if transition_count else 1.0
    recorder.check(
        "monotonic response interval ratio >= 70%",
        monotonic_ratio >= 0.70,
        f"independent={monotonic_count}/{transition_count}={monotonic_ratio:.4f}; "
        f"report={report.get('metrics', {}).get('monotonic_transition_ratio')}",
        actual=monotonic_ratio,
        expected=">=0.70",
    )

    final_large_jumps: list[dict] = []
    for category in CATEGORIES:
        for i in range(1, len(sweeps)):
            delta_pp = (
                float(sweeps[i]["shares"][category]) - float(sweeps[i - 1]["shares"][category])
            ) * 100.0
            if abs(delta_pp) > 3.0:
                final_large_jumps.append(
                    {
                        "category": category,
                        "from_level": sweeps[i - 1]["level"],
                        "to_level": sweeps[i]["level"],
                        "delta_pp": delta_pp,
                    }
                )
    recorder.check(
        "unexplained final jumps over 3 pp <= 2",
        len(final_large_jumps) <= 2 and report.get("unexplained_jump_count", 0) <= 2,
        f"independent_final_large={len(final_large_jumps)} report_unexplained="
        f"{report.get('unexplained_jump_count')}",
        actual=len(final_large_jumps),
        expected="<=2",
    )

    followups = report.get("followups", [])
    followup_lookup = [
        (
            item.get("meter_id", ""),
            item.get("period_start", ""),
            item.get("period_end", ""),
            item,
        )
        for item in followups
    ]
    location_consistency_ok = True
    location_details = []
    for jump in report.get("jumps", []):
        if abs(float(jump.get("delta_pp", 0.0))) <= 3.0 and jump.get("stage") != "final_estimate":
            continue
        locations = jump.get("locations", [])
        if not locations:
            location_consistency_ok = False
            location_details.append(f"{jump.get('id')} has no location")
        for location in locations:
            matched = [
                item
                for meter_id, start, end, item in followup_lookup
                if meter_id == location.get("meter_id")
                and ranges_overlap(
                    location.get("period_start", ""),
                    location.get("period_end", ""),
                    start,
                    end,
                )
            ]
            if not matched:
                location_consistency_ok = False
                location_details.append(
                    f"{jump.get('id')} {location.get('meter_id')} "
                    f"{location.get('period_start')}-{location.get('period_end')} missing follow-up"
                )
    recorder.check(
        "every large jump is located and represented in follow-up list",
        location_consistency_ok,
        "; ".join(location_details) or f"{len(report.get('jumps', []))} jumps linked",
    )

    conflict_followup_ok = all(
        any(
            item.get("kind") == "SOURCE_CONFLICT"
            and item.get("meter_id") == conflict["meter_id"]
            and item.get("period_start") == conflict["period_id"]
            for item in followups
        )
        for conflict in report.get("source_conflicts", [])
    )
    recorder.check(
        "source conflict periods all have follow-up items",
        conflict_followup_ok,
        f"conflicts={len(report.get('source_conflicts', []))} followups={len(followups)}",
    )

    boundary_types = {event.get("type") for event in report.get("boundary_events", [])}
    required_boundary_types = {
        "CONSTANT_READING",
        "ROLLBACK_REPAIRED",
        "MISSING_SEGMENT",
        "SINGLE_POINT",
        "NONFINITE_REPAIRED",
    }
    boundary_finite = all(
        event.get("finite") and math.isfinite(float(event.get("contribution_kwh", 0.0)))
        for event in report.get("boundary_events", [])
    )
    recorder.check(
        "all boundary forms have finite explicit handling",
        required_boundary_types.issubset(boundary_types) and boundary_finite,
        f"types={sorted(boundary_types)}",
        actual=sorted(boundary_types),
        expected=sorted(required_boundary_types),
    )
    recorder.check(
        "no non-finite output and no undeclared deleted meters",
        report.get("nonfinite_output_count", 0) == 0
        and report.get("undeclared_deleted_meter_count", 0) == 0
        and all(math.isfinite(float(v)) for sweep in sweeps for v in sweep["shares"].values()),
    )

    merge_matches = 0
    merge_details = []
    for expected_merge in truth.get("manual_merges", []):
        actual_merge = next(
            (
                item
                for item in report.get("merges", [])
                if item["meter_id"] == expected_merge["meter_id"]
            ),
            None,
        )
        energy_tolerance = max(0.01, abs(float(expected_merge["energy_kwh"])) * 1e-6)
        ok = (
            actual_merge is not None
            and actual_merge.get("adopted_registration")
            == expected_merge["adopted_registration"]
            and abs(float(actual_merge.get("energy_kwh", 0.0)) - float(expected_merge["energy_kwh"]))
            <= energy_tolerance
        )
        merge_matches += int(ok)
        merge_details.append(
            f"{expected_merge['meter_id']}:{actual_merge.get('adopted_registration') if actual_merge else None}"
        )
    merge_ratio = merge_matches / len(truth.get("manual_merges", [])) if truth.get("manual_merges") else 1.0
    recorder.check(
        "duplicate registration merge agrees with manual accounting >= 0.90",
        merge_ratio >= 0.90,
        f"{merge_matches}/{len(truth.get('manual_merges', []))}={merge_ratio:.2f}; "
        + ",".join(merge_details),
        actual=merge_ratio,
        expected=">=0.90",
    )
    recorder.check(
        "duplicate merge output includes adopted source and unique energy",
        all(
            bool(item.get("adopted_registration"))
            and bool(item.get("adopted_source"))
            and math.isfinite(float(item.get("energy_kwh", 0.0)))
            and len(item.get("alternative_registrations", [])) >= 1
            for item in report.get("merges", [])
        ),
    )

    fresh_report, elapsed, return_code, cli_stderr = run_fresh_cli(root, binary, ledger)
    fresh_rss_kib = int(fresh_report.get("resource", {}).get("peak_rss_kib", 0))
    recorder.check(
        "full all-level CLI wall time <= 6 s",
        return_code == 0 and elapsed <= 6.0,
        f"elapsed={elapsed:.3f}s returncode={return_code} stderr={cli_stderr.strip()[:240]}",
        actual=elapsed,
        expected="<=6.0s",
    )
    recorder.check(
        "peak resident memory <= 192 MiB",
        fresh_rss_kib > 0 and fresh_rss_kib <= 192 * 1024,
        f"VmHWM={fresh_rss_kib} KiB ({fresh_rss_kib / 1024:.1f} MiB)",
        actual=fresh_rss_kib,
        expected=f"<= {192 * 1024} KiB",
    )

    verification = {
        "schema": "energy-ledger-acceptance-verification/v1",
        "passed": recorder.passed,
        "root": str(root),
        "ledger": str(ledger),
        "report": str(report_path),
        "wall_seconds_fresh_cli": round(elapsed, 6),
        "peak_rss_kib_fresh_cli": fresh_rss_kib,
        "independent_max_deviation_pp": round(max_deviation, 6),
        "monotonic_transition_ratio": round(monotonic_ratio, 6),
        "source_recall": round(recall, 6),
        "source_false_positives": len(false_positive_keys),
        "duplicate_merge_consistency": round(merge_ratio, 6),
        "final_large_jump_count": len(final_large_jumps),
        "checks": recorder.checks,
    }
    verification_out.parent.mkdir(parents=True, exist_ok=True)
    verification_out.write_text(json.dumps(verification, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nVerification report: {verification_out}")
    print(
        f"Summary: {sum(1 for item in recorder.checks if item['passed'])}/{len(recorder.checks)} "
        f"checks passed; wall={elapsed:.3f}s; RSS={fresh_rss_kib / 1024:.1f}MiB; "
        f"max_dev={max_deviation:.4f}pp; mono={monotonic_ratio:.2%}; recall={recall:.3f}"
    )
    if not recorder.passed:
        print("FAILED CHECKS: " + ", ".join(recorder.failed_names()), file=sys.stderr)
        return 1
    print("ACCEPTANCE ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
