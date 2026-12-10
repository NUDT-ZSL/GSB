#!/usr/bin/env python3
"""Independent acceptance checker for the pollinator aggregation kernel."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reference_oracle as oracle


class Recorder:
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
        return all(check["passed"] for check in self.checks)


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def relative_error(value: float, reference: float) -> float:
    if abs(reference) <= 1e-12:
        return 0.0 if abs(value) <= 1e-12 else math.inf
    return abs(value - reference) / abs(reference)


def interval_covers(interval: dict, value: float) -> bool:
    return interval["lo"] - 1e-9 <= value <= interval["hi"] + 1e-9


def group_map(aggregate: dict) -> dict[int, dict]:
    return {int(group["group_id"]): group for group in aggregate["groups"]}


def order_from_groups(groups: list[dict]) -> list[int]:
    return [
        int(group["group_id"])
        for group in sorted(
            groups, key=lambda group: (-group["richness"], int(group["group_id"]))
        )
    ]


def common_prefix(reference: list[int], candidate: list[int]) -> int:
    length = 0
    for left, right in zip(reference, candidate):
        if left != right:
            break
        length += 1
    return length


def all_reversed_pairs(reference: list[int], candidate: list[int]) -> set[tuple[int, int]]:
    cand_pos = {group: index + 1 for index, group in enumerate(candidate)}
    pairs = set()
    for left in range(len(reference)):
        for right in range(left + 1, len(reference)):
            a, b = reference[left], reference[right]
            if cand_pos[a] > cand_pos[b]:
                pairs.add((a, b))
    return pairs


def percentile(samples: list[float], fraction: float) -> float:
    ordered = sorted(samples)
    index = min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))
    return ordered[index]


def measure_runs(binary: Path, ledger: Path, repeat: int) -> tuple[list[float], Path]:
    durations = []
    for _ in range(repeat):
        start = time.perf_counter()
        subprocess.run(
            [str(binary), "analyze", "--ledger", str(ledger)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        durations.append((time.perf_counter() - start) * 1000.0)
    return durations, ledger


def peak_rss_mib(binary: Path, ledger: Path) -> float:
    with tempfile.NamedTemporaryFile("w+", delete=False) as handle:
        time_file = Path(handle.name)
    try:
        subprocess.run(
            [
                "/usr/bin/time",
                "-f",
                "%M",
                "-o",
                str(time_file),
                str(binary),
                "analyze",
                "--ledger",
                str(ledger),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        kib = float(time_file.read_text(encoding="utf-8").strip().splitlines()[-1])
        return kib / 1024.0
    finally:
        time_file.unlink(missing_ok=True)


def verify_corpus(
    recorder: Recorder,
    label: str,
    ledger_path: Path,
    report: dict,
    reference: dict,
    ledger: oracle.Ledger,
    baseline: bool,
    measured: dict | None,
) -> list[str]:
    failures: list[str] = []
    prefix = f"{label}: "
    periods = len(ledger.periods)
    groups = len(ledger.groups)
    positive_counts = [
        entry["total_count"]
        for entry in reference["group_entries"].values()
        if entry["total_count"] > 0
    ]
    durations = [
        entry["effective_duration_sec"]
        for entry in reference["group_entries"].values()
        if entry["effective_duration_sec"] > 0
    ]
    count_span = max(positive_counts) / max(1, min(positive_counts)) if positive_counts else 0
    duration_span = max(durations) / min(durations) if durations else 0

    if baseline:
        recorder.check(
            prefix + "baseline period count in 200..600",
            200 <= periods <= 600,
            f"periods={periods}",
            actual=periods,
            expected=[200, 600],
        )
        recorder.check(
            prefix + "baseline group count >= 6",
            groups >= 6,
            f"groups={groups}",
            actual=groups,
            expected=6,
        )
        recorder.check(
            prefix + "durations span at least two orders",
            duration_span >= 100.0,
            f"duration span={duration_span:.2f}x",
            actual=duration_span,
            expected=100.0,
        )
        recorder.check(
            prefix + "counts span at least two orders",
            count_span >= 100.0,
            f"count span={count_span:.2f}x",
            actual=count_span,
            expected=100.0,
        )

    # Reference and native primary must equal the independent oracle.
    oracle_order = reference["order"]
    report_order = report["reference"]["order"]
    recorder.check(
        prefix + "reference ranking equals independent oracle",
        report_order == oracle_order,
        f"report={report_order[:5]}... oracle={oracle_order[:5]}...",
        actual=report_order,
        expected=oracle_order,
    )
    reference_groups = group_map(report["reference"])
    oracle_groups = reference["group_entries"]
    max_reference_point_error = 0.0
    for group_id, expected in oracle_groups.items():
        actual = reference_groups.get(group_id)
        if actual is None:
            max_reference_point_error = math.inf
            break
        max_reference_point_error = max(
            max_reference_point_error,
            relative_error(actual["richness"], expected["richness"]),
            relative_error(actual["evenness"], expected["evenness"]),
        )
    recorder.check(
        prefix + "reference values match independent oracle",
        max_reference_point_error <= 1e-9,
        f"max reference point error={max_reference_point_error:.3g}",
        actual=max_reference_point_error,
        expected=1e-9,
    )
    primary_groups = group_map(report["primary"])
    primary_order = report["primary"]["order"]
    recorder.check(
        prefix + "primary ranking equals oracle reference ranking",
        primary_order == oracle_order,
        f"primary prefix={common_prefix(primary_order, oracle_order)}/{groups}",
        actual=primary_order,
        expected=oracle_order,
    )

    max_richness_bias = 0.0
    max_evenness_bias = 0.0
    max_width_ratio = 0.0
    coverage_failures = []
    finite_failures = []
    for group_id, expected in oracle_groups.items():
        actual = primary_groups.get(group_id)
        if actual is None:
            coverage_failures.append(group_id)
            continue
        richness_bias = relative_error(actual["richness"], expected["richness"])
        evenness_bias = relative_error(actual["evenness"], expected["evenness"])
        max_richness_bias = max(max_richness_bias, richness_bias)
        max_evenness_bias = max(max_evenness_bias, evenness_bias)
        if not interval_covers(actual["richness_ci"], expected["richness"]):
            coverage_failures.append(group_id)
        if not interval_covers(actual["evenness_ci"], expected["evenness"]):
            coverage_failures.append(group_id)
        reference_width_r = expected["richness_ci"]["width"]
        reference_width_e = expected["evenness_ci"]["width"]
        ratio_r = actual["richness_ci"]["width"] / max(reference_width_r, 1e-12)
        ratio_e = actual["evenness_ci"]["width"] / max(reference_width_e, 1e-12)
        max_width_ratio = max(max_width_ratio, ratio_r, ratio_e)
        for key in ("richness_ci", "evenness_ci"):
            interval = actual[key]
            if not interval["finite"] or not math.isfinite(interval["width"]):
                finite_failures.append((group_id, key))
            if interval["width"] > 1e12:
                finite_failures.append((group_id, key + "_unbounded"))

    recorder.check(
        prefix + "richness relative bias <= 12%",
        max_richness_bias <= 0.12 + 1e-12,
        f"max richness bias={max_richness_bias:.3g}",
        actual=max_richness_bias,
        expected=0.12,
    )
    recorder.check(
        prefix + "evenness relative bias <= 12%",
        max_evenness_bias <= 0.12 + 1e-12,
        f"max evenness bias={max_evenness_bias:.3g}",
        actual=max_evenness_bias,
        expected=0.12,
    )
    recorder.check(
        prefix + "all group intervals cover reference",
        not coverage_failures,
        f"coverage failures={coverage_failures}",
        actual=coverage_failures,
        expected=[],
    )
    recorder.check(
        prefix + "interval width ratio <= 1.2",
        max_width_ratio <= 1.2 + 1e-9,
        f"max width ratio={max_width_ratio:.3g}",
        actual=max_width_ratio,
        expected=1.2,
    )
    recorder.check(
        prefix + "all intervals finite and bounded",
        not finite_failures,
        f"finite failures={finite_failures}",
        actual=finite_failures,
        expected=[],
    )

    tier_failures = []
    swap_failures = []
    contradiction_periods = []
    tier_names = []
    expected_tiers = {"native", "cohort2", "cohort3", "mixed", "scale_half", "scale_double"}
    actual_tiers = {tier["name"] for tier in report["tiers"]}
    recorder.check(
        prefix + "all partition/scale tiers present",
        expected_tiers.issubset(actual_tiers),
        f"tiers={sorted(actual_tiers)}",
        actual=sorted(actual_tiers),
        expected=sorted(expected_tiers),
    )
    for tier in report["tiers"]:
        tier_names.append(tier["name"])
        tier_order = order_from_groups(tier["groups"])
        if tier_order != tier["order"]:
            tier_failures.append((tier["name"], "order does not match group estimates"))
        prefix_length = common_prefix(oracle_order, tier_order)
        prefix_ratio = prefix_length / groups if groups else 1.0
        if tier["consistent_prefix_length"] != prefix_length:
            tier_failures.append((tier["name"], "prefix length mismatch"))
        if abs(tier["consistent_prefix_ratio"] - prefix_ratio) > 1e-9:
            tier_failures.append((tier["name"], "prefix ratio mismatch"))
        if prefix_ratio + 1e-12 < 0.75:
            tier_failures.append((tier["name"], f"prefix ratio {prefix_ratio}"))

        expected_pairs = all_reversed_pairs(oracle_order, tier_order)
        reported_pairs = {
            (int(pair["group_a"]), int(pair["group_b"]))
            for pair in report["swap_pairs"]
            if pair["tier"] == tier["name"]
        }
        if reported_pairs != expected_pairs:
            swap_failures.append((tier["name"], "swap pair list mismatch"))
        if tier["order_swaps"] != len(expected_pairs):
            swap_failures.append((tier["name"], "swap count mismatch"))
        for pair in report["swap_pairs"]:
            if pair["tier"] != tier["name"]:
                continue
            a, b = int(pair["group_a"]), int(pair["group_b"])
            ref_pos = {group: index + 1 for index, group in enumerate(oracle_order)}
            tier_pos = {group: index + 1 for index, group in enumerate(tier_order)}
            if not (
                pair["reference_a_position"] == ref_pos[a]
                and pair["reference_b_position"] == ref_pos[b]
                and pair["tier_a_position"] == tier_pos[a]
                and pair["tier_b_position"] == tier_pos[b]
            ):
                swap_failures.append((tier["name"], f"pair positions {a},{b}"))
            if (
                pair["reference_a_position"] <= prefix_length
                and pair["reference_b_position"] <= prefix_length
            ):
                contradiction_periods.append((tier["name"], a, b))
    recorder.check(
        prefix + "tier rankings and prefix lengths",
        not tier_failures,
        f"failures={tier_failures}",
        actual=tier_failures,
        expected=[],
    )
    recorder.check(
        prefix + "swap-pair lists match tier orders",
        not swap_failures,
        f"failures={swap_failures}",
        actual=swap_failures,
        expected=[],
    )
    recorder.check(
        prefix + "consistent prefix >= 3/4 for every tier",
        all(
            tier["consistent_prefix_ratio"] + 1e-12 >= 0.75
            for tier in report["tiers"]
        ),
        f"min prefix={min(tier['consistent_prefix_ratio'] for tier in report['tiers']):.6f}",
        actual=min(tier["consistent_prefix_ratio"] for tier in report["tiers"]),
        expected=0.75,
    )
    recorder.check(
        prefix + "swap list and prefix have no contradictions",
        not contradiction_periods,
        f"contradictions={contradiction_periods}",
        actual=contradiction_periods,
        expected=[],
    )

    interrupted_periods = reference["interrupted_periods"]
    reported_periods = sorted(int(item["period"]) for item in report["incomparable_periods"])
    fraction = len(reported_periods) / periods if periods else 0.0
    recorder.check(
        prefix + "incomparable periods <= 15% of periods",
        fraction <= 0.15 + 1e-12,
        f"incomparable={len(reported_periods)}/{periods}={fraction:.4f}",
        actual=fraction,
        expected=0.15,
    )
    recorder.check(
        prefix + "incomparable list exactly equals interrupted periods",
        reported_periods == interrupted_periods,
        f"reported={reported_periods[:6]}... interrupted={interrupted_periods[:6]}...",
        actual=reported_periods,
        expected=interrupted_periods,
    )
    recorder.check(
        prefix + "every incomparable period is group-specific",
        all(
            item["dominant_group"] > 0
            and item["dominant_group"] in item["affected_groups"]
            and item["affected_group_count"] >= 1
            and len(item["cells"]) >= 1
            for item in report["incomparable_periods"]
        ),
        "expected dominant group, affected groups, and traceable cells",
        actual=len(report["incomparable_periods"]),
        expected=len(interrupted_periods),
    )
    tier_position_map = {
        tier["name"]: {group: index + 1 for index, group in enumerate(tier["order"])}
        for tier in report["tiers"]
    }
    rank_failures = []
    for item in report["incomparable_periods"]:
        dominant = int(item["dominant_group"])
        dominant_cells = [cell for cell in item["cells"] if int(cell["group"]) == dominant]
        expected_duration = sum(int(cell["duration_sec"]) for cell in dominant_cells)
        expected_count = sum(int(cell["count"]) for cell in dominant_cells)
        if (
            int(item["dominant_duration_sec"]) != expected_duration
            or int(item["dominant_count"]) != expected_count
        ):
            rank_failures.append((item["period"], "dominant composition"))
        for tier_name, positions in tier_position_map.items():
            if item["dominant_rank_by_tier"].get(tier_name) != positions.get(dominant):
                rank_failures.append((item["period"], tier_name))
        values = list(item["dominant_rank_by_tier"].values())
        if item["dominant_rank_swing"] != max(values) - min(values):
            rank_failures.append((item["period"], "swing"))
    recorder.check(
        prefix + "incomparable period ranking swing traceable",
        not rank_failures,
        f"failures={rank_failures}",
        actual=rank_failures,
        expected=[],
    )

    oracle_cells = sorted(
        (
            cell["period"],
            cell["plot"],
            cell["group"],
            cell["duration_sec"],
            cell["count"],
        )
        for cell in report["removed_interrupted_cells"]
    )
    ledger_cells = sorted(
        (
            cell["period"],
            cell["plot"],
            cell["group"],
            cell["duration_sec"],
            cell["count"],
        )
        for cell in [
            {
                "period": record.period,
                "plot": record.plot,
                "group": record.group,
                "duration_sec": record.duration,
                "count": record.count,
            }
            for record in ledger.records
            if record.interrupted
        ]
    )
    recorder.check(
        prefix + "interrupted-cell removal exactly traceable",
        oracle_cells == ledger_cells,
        f"removed={len(oracle_cells)} ledger interrupted={len(ledger_cells)}",
        actual=len(oracle_cells),
        expected=len(ledger_cells),
    )

    class_map = {item["name"]: item for item in report["classes"]}
    class_failures = []
    for expected in reference["classes"]:
        actual = class_map.get(expected["name"])
        if actual is None:
            class_failures.append((expected["name"], "missing"))
            continue
        for key in ("group_ids", "group_count", "effective_records", "effective_duration_sec", "total_count"):
            if actual[key] != expected[key]:
                class_failures.append((expected["name"], key, actual[key], expected[key]))
    recorder.check(
        prefix + "boundary classes explicit and complete",
        not class_failures,
        f"failures={class_failures}",
        actual=class_failures,
        expected=[],
    )
    recorder.check(
        prefix + "no group merging",
        report["summary"]["groups_merged"] == 0 and len(primary_groups) == groups,
        f"merged={report['summary']['groups_merged']} groups={len(primary_groups)}",
        actual=report["summary"]["groups_merged"],
        expected=0,
    )
    recorder.check(
        prefix + "no boundary period dropped",
        report["summary"]["boundary_periods_dropped"] == 0,
        f"present={report['summary']['boundary_periods_present']} dropped={report['summary']['boundary_periods_dropped']}",
        actual=report["summary"]["boundary_periods_dropped"],
        expected=0,
    )

    interrupted_bias = 0.0
    interrupted_estimate_failures = []
    for group_id, expected in oracle_groups.items():
        actual = primary_groups[group_id]
        interrupted_bias = max(
            interrupted_bias,
            float(actual["deviation_with_interrupted_reference"]),
        )
        if relative_error(
            actual["richness_with_interrupted"], expected["with_interrupted_richness"]
        ) > 1e-9:
            interrupted_estimate_failures.append(group_id)
    recorder.check(
        prefix + "before/after interruption bias <= 20%",
        interrupted_bias <= 0.20 + 1e-12,
        f"max bias={interrupted_bias:.4g}",
        actual=interrupted_bias,
        expected=0.20,
    )
    recorder.check(
        prefix + "before/after estimates match independent oracle",
        not interrupted_estimate_failures,
        f"failures={interrupted_estimate_failures}",
        actual=interrupted_estimate_failures,
        expected=[],
    )

    sorted_duration = sorted(
        primary_groups.values(),
        key=lambda group: (group["effective_duration_sec"], group["group_id"]),
    )
    max_count_group = max(
        primary_groups.values(), key=lambda group: (group["total_count"], -group["group_id"])
    )
    rel_width = lambda group: group["richness_ci"]["width"] / max(group["richness"], 1e-9)
    shortest_ratio = (
        max(rel_width(sorted_duration[0]), rel_width(sorted_duration[1]))
        / max(rel_width(max_count_group), 1e-12)
    )
    recorder.check(
        prefix + "shortest-two interval allowance <= 2.5x",
        shortest_ratio <= 2.5 + 1e-9,
        f"ratio={shortest_ratio:.4f}",
        actual=shortest_ratio,
        expected=2.5,
    )
    large_group_reference_ratio = (
        max_count_group["richness_ci"]["width"]
        / max(oracle_groups[max_count_group["group_id"]]["richness_ci"]["width"], 1e-12)
    )
    recorder.check(
        prefix + "large-observation interval not sacrificed",
        0.9 <= large_group_reference_ratio <= 1.2 + 1e-9,
        f"large-group width/reference={large_group_reference_ratio:.4f}",
        actual=large_group_reference_ratio,
        expected=[0.9, 1.2],
    )

    summary = report["summary"]
    summary_errors = []
    if abs(float(summary["max_richness_relative_deviation"]) - max_richness_bias) > 1e-9:
        summary_errors.append("richness bias summary")
    if abs(float(summary["max_evenness_relative_deviation"]) - max_evenness_bias) > 1e-9:
        summary_errors.append("evenness bias summary")
    if abs(float(summary["max_interval_width_ratio"]) - max_width_ratio) > 1e-9:
        summary_errors.append("width summary")
    if abs(float(summary["max_interrupted_estimate_deviation"]) - interrupted_bias) > 1e-9:
        summary_errors.append("interruption summary")
    if int(summary["ranking_contradiction_count"]) != len(contradiction_periods):
        summary_errors.append("ranking contradiction count")
    if int(summary["swapped_pair_count"]) != len(report["swap_pairs"]):
        summary_errors.append("swap pair count")
    if bool(summary["width_allowance_ok"]) != (shortest_ratio <= 2.5 + 1e-9):
        summary_errors.append("width allowance flag")
    recorder.check(
        prefix + "report summary fields agree with recomputation",
        not summary_errors,
        f"summary errors={summary_errors}",
        actual=summary_errors,
        expected=[],
    )

    if measured is not None:
        time_limit = 2500.0 if baseline else 6000.0
        memory_limit = 256.0 if baseline else 384.0
        recorder.check(
            prefix + "measured p95 <= limit",
            measured["p95_ms"] <= time_limit + 1e-9,
            f"p95={measured['p95_ms']:.2f} ms limit={time_limit} ms",
            actual=measured["p95_ms"],
            expected=time_limit,
        )
        recorder.check(
            prefix + "peak RSS <= limit",
            measured["peak_rss_mib"] <= memory_limit + 1e-9,
            f"peak RSS={measured['peak_rss_mib']:.2f} MiB limit={memory_limit} MiB",
            actual=measured["peak_rss_mib"],
            expected=memory_limit,
        )

    if not recorder.passed:
        failures.append(label)
    return failures


def attach_with_interrupted(reference: dict, ledger: oracle.Ledger) -> dict:
    with_interrupted = oracle.build_reference(ledger, include_interrupted=True)
    for group_id, entry in reference["group_entries"].items():
        other = with_interrupted["group_entries"][group_id]
        entry["with_interrupted_richness"] = other["richness"]
        entry["with_interrupted_evenness"] = other["evenness"]
        entry["deviation_with_interrupted_reference"] = relative_error(
            other["richness"], entry["richness"]
        )
    return reference


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--baseline-ledger", required=True, type=Path)
    parser.add_argument("--baseline-report", required=True, type=Path)
    parser.add_argument("--baseline-reference", required=True, type=Path)
    parser.add_argument("--triple-ledger", required=True, type=Path)
    parser.add_argument("--triple-report", required=True, type=Path)
    parser.add_argument("--triple-reference", required=True, type=Path)
    parser.add_argument("--verification-out", required=True, type=Path)
    parser.add_argument("--baseline-repeat", type=int, default=10)
    parser.add_argument("--triple-repeat", type=int, default=3)
    parser.add_argument("--skip-measure", action="store_true")
    args = parser.parse_args()

    recorder = Recorder()
    baseline_ledger = oracle.parse_ledger(args.baseline_ledger)
    triple_ledger = oracle.parse_ledger(args.triple_ledger)
    baseline_reference = attach_with_interrupted(oracle.build_reference(baseline_ledger),
                                                 baseline_ledger)
    triple_reference = attach_with_interrupted(oracle.build_reference(triple_ledger),
                                               triple_ledger)

    stored_baseline = load_json(args.baseline_reference)
    stored_triple = load_json(args.triple_reference)
    baseline_reference_error = max(
        relative_error(
            stored_baseline["group_entries"][str(group)]["richness"]
            if str(group) in stored_baseline["group_entries"]
            else stored_baseline["group_entries"][group]["richness"],
            expected["richness"],
        )
        for group, expected in baseline_reference["group_entries"].items()
    )
    triple_reference_error = max(
        relative_error(
            stored_triple["group_entries"][str(group)]["richness"]
            if str(group) in stored_triple["group_entries"]
            else stored_triple["group_entries"][group]["richness"],
            expected["richness"],
        )
        for group, expected in triple_reference["group_entries"].items()
    )
    recorder.check(
        "stored baseline reference matches independent recomputation",
        stored_baseline["order"] == baseline_reference["order"]
        and len(stored_baseline["group_entries"]) == len(baseline_reference["group_entries"])
        and baseline_reference_error <= 1e-9,
        f"groups={len(stored_baseline['group_entries'])} max_error={baseline_reference_error:.3g}",
        actual=baseline_reference_error,
        expected=1e-9,
    )
    recorder.check(
        "stored triple reference matches independent recomputation",
        stored_triple["order"] == triple_reference["order"]
        and len(stored_triple["group_entries"]) == len(triple_reference["group_entries"])
        and triple_reference_error <= 1e-9,
        f"groups={len(stored_triple['group_entries'])} max_error={triple_reference_error:.3g}",
        actual=triple_reference_error,
        expected=1e-9,
    )

    baseline_report = load_json(args.baseline_report)
    triple_report = load_json(args.triple_report)

    baseline_measured = None
    triple_measured = None
    if not args.skip_measure:
        baseline_durations, _ = measure_runs(args.binary, args.baseline_ledger, args.baseline_repeat)
        baseline_measured = {
            "p95_ms": percentile(baseline_durations, 0.95),
            "peak_rss_mib": peak_rss_mib(args.binary, args.baseline_ledger),
        }
        triple_durations, _ = measure_runs(args.binary, args.triple_ledger, args.triple_repeat)
        triple_measured = {
            "p95_ms": percentile(triple_durations, 0.95),
            "peak_rss_mib": peak_rss_mib(args.binary, args.triple_ledger),
        }

    failures: list[str] = []
    failures.extend(
        verify_corpus(
            recorder,
            "baseline",
            args.baseline_ledger,
            baseline_report,
            baseline_reference,
            baseline_ledger,
            True,
            baseline_measured,
        )
    )
    failures.extend(
        verify_corpus(
            recorder,
            "triple",
            args.triple_ledger,
            triple_report,
            triple_reference,
            triple_ledger,
            False,
            triple_measured,
        )
    )

    recorder.check(
        "baseline and triple checks simultaneously pass",
        not failures,
        f"corpora with failures={failures}",
        actual=failures,
        expected=[],
    )
    report = {
        "schema": "pollinator-acceptance-v1",
        "passed": recorder.passed,
        "checks": recorder.checks,
        "failed_checks": [check["name"] for check in recorder.checks if not check["passed"]],
        "baseline_measured": baseline_measured,
        "triple_measured": triple_measured,
    }
    args.verification_out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print()
    if recorder.passed:
        print("ACCEPTANCE ALL CHECKS PASSED")
        return 0
    print("ACCEPTANCE FAILED")
    for check in recorder.checks:
        if not check["passed"]:
            print(f"  - {check['name']}: {check['detail']}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
