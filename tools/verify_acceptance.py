#!/usr/bin/env python3
"""Independent acceptance checks for the phytoplankton diagnosis kernel."""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any


class Checker:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []
        self.failures = 0

    def check(self, name: str, condition: bool, detail: Any) -> None:
        self.checks.append(
            {"name": name, "passed": bool(condition), "detail": detail}
        )
        if not condition:
            self.failures += 1
            print(f"FAIL {name}: {detail}")
        else:
            print(f"PASS {name}: {detail}")


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def station_categories(report: dict) -> dict[tuple[str, str], dict]:
    return {
        (station["station"], category["category"]): category
        for station in report["stations"]
        for category in station["categories"]
    }


def overall_categories(report: dict) -> dict[str, dict]:
    return {
        category["category"]: category
        for category in report.get("overall", {}).get("categories", [])
    }


def relative_deviation(estimate: float, reference: float) -> float:
    if abs(reference) <= 1e-15:
        return abs(estimate)
    return abs(estimate - reference) / abs(reference)


def strip_timing(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: strip_timing(item) for key, item in value.items() if key != "timing"}
    if isinstance(value, list):
        return [strip_timing(item) for item in value]
    return value


def run_tool(
    binary: Path,
    ledger: Path,
    specs: Path,
    out: Path,
    *extra: str,
    stdout: bool = False,
) -> subprocess.CompletedProcess:
    command = [
        str(binary),
        str(ledger),
        "--taxonomy",
        str(specs / "taxonomy.txt"),
        "--length-spec",
        str(specs / "length_spec.txt"),
    ]
    if not stdout:
        command += ["--json", str(out), "--quiet"]
    command += list(extra)
    return subprocess.run(command, check=False, text=True, capture_output=True)


def verify_reference(
    checker: Checker, label: str, report: dict, reference: dict
) -> None:
    report_map = station_categories(report)
    reference_map = {
        (station["station"], category["category"]): category
        for station in reference["stations"]
        for category in station["categories"]
    }
    checker.check(
        f"{label} station-category coverage",
        set(report_map) == set(reference_map),
        {
            "missing": sorted(set(reference_map) - set(report_map)),
            "extra": sorted(set(report_map) - set(reference_map)),
        },
    )
    deviations = []
    covered = 0
    for key, expected in reference_map.items():
        actual = report_map.get(key)
        if actual is None:
            continue
        deviations.append(
            (
                relative_deviation(actual["proportion"], expected["proportion"]),
                key,
            )
        )
        covered += int(
            actual["ci95_low"] - 1e-12
            <= expected["proportion"]
            <= actual["ci95_high"] + 1e-12
        )
    maximum = max(deviations, default=(math.inf, ("", "")))
    checker.check(
        f"{label} direct weighted deviation",
        maximum[0] <= 0.02,
        {"max_relative_deviation": maximum[0], "at": maximum[1]},
    )
    checker.check(
        f"{label} interval coverage",
        bool(deviations) and covered / len(deviations) >= 0.90,
        {"covered": covered, "total": len(deviations)},
    )

    report_overall = overall_categories(report)
    reference_overall = {
        category["category"]: category for category in reference["overall"]["categories"]
    }
    overall_worst = 0.0
    for category, expected in reference_overall.items():
        actual = report_overall.get(category)
        if actual:
            overall_worst = max(
                overall_worst,
                relative_deviation(actual["proportion"], expected["proportion"]),
            )
    checker.check(
        f"{label} overall direct weighted deviation",
        overall_worst <= 0.02,
        {"max_relative_deviation": overall_worst},
    )


def verify_stability(checker: Checker, base: dict, variant: dict, label: str) -> None:
    base_map = station_categories(base)
    variant_map = station_categories(variant)
    worst = 0.0
    worst_key = ("", "")
    decision_differences = 0
    range_crossings = 0
    for key, expected in base_map.items():
        actual = variant_map.get(key)
        if actual is None:
            worst = math.inf
            worst_key = key
            continue
        deviation = relative_deviation(actual["proportion"], expected["proportion"])
        if deviation > worst:
            worst = deviation
            worst_key = key
        decision_differences += int(actual["decision"] != expected["decision"])
        range_crossings += int(
            (actual["proportion"] > 0.5) != (expected["proportion"] > 0.5)
        )
    checker.check(
        f"{label} relative share change",
        worst <= 0.06,
        {"max_relative_change": worst, "at": worst_key},
    )
    checker.check(
        f"{label} decision/range direction",
        decision_differences == 0 and range_crossings == 0,
        {
            "decision_differences": decision_differences,
            "half_range_crossings": range_crossings,
        },
    )


def verify_order(
    checker: Checker,
    binary: Path,
    specs: Path,
    base_ledger: Path,
    shuffled_ledger: Path,
    out_dir: Path,
) -> None:
    base_out = out_dir / "order-base.json"
    shuffled_out = out_dir / "order-shuffled.json"
    reverse_out = out_dir / "order-reverse.json"
    run_tool(binary, base_ledger, specs, base_out)
    run_tool(binary, shuffled_ledger, specs, shuffled_out)
    run_tool(
        binary,
        shuffled_ledger,
        specs,
        reverse_out,
        "--station-order",
        "reverse",
        "--voyage-order",
        "reverse",
    )
    base = strip_timing(load_json(base_out))
    shuffled = strip_timing(load_json(shuffled_out))
    reverse = strip_timing(load_json(reverse_out))
    checker.check(
        "voyage-order field identity",
        base == shuffled,
        {"different_top_level": sorted(key for key in base if base.get(key) != shuffled.get(key))},
    )
    checker.check(
        "station-order field identity",
        shuffled == reverse,
        {"different_top_level": sorted(key for key in shuffled if shuffled.get(key) != reverse.get(key))},
    )


def verify_boundary(
    checker: Checker, without: dict, with_boundary: dict
) -> None:
    without_map = station_categories(without)
    with_map = station_categories(with_boundary)
    ratios = []
    decision_differences = 0
    missing = []
    for item in with_boundary["boundary_review_list"]:
        key = (item["station"], item["category"])
        if key not in without_map or key not in with_map:
            missing.append(key)
            continue
        base_width = without_map[key]["ci_width"]
        new_width = with_map[key]["ci_width"]
        ratio = new_width / base_width if base_width > 0 else math.inf
        ratios.append((ratio, key, item["voyage"]))
        decision_differences += int(
            without_map[key]["decision"] != with_map[key]["decision"]
        )
    checker.check(
        "boundary review retains comparable station-categories",
        not missing and bool(ratios),
        {"missing": missing, "items": len(ratios)},
    )
    checker.check(
        "boundary interval width",
        bool(ratios) and max(item[0] for item in ratios) <= 1.5,
        {
            "max_width_ratio": max((item[0] for item in ratios), default=math.inf),
            "at": max(ratios, default=(math.inf, ("", ""), ""))[1:],
        },
    )
    checker.check(
        "boundary decision identity",
        decision_differences == 0,
        {"decision_differences": decision_differences},
    )
    for item in with_boundary["boundary_review_list"]:
        checker.check(
            "boundary review identity",
            all(item.get(field) for field in ("station", "category", "voyage"))
            and item.get("retained_in_summary") is True,
            item,
        )


def verify_attribution(checker: Checker, report: dict, label: str) -> None:
    duplicate_missing = []
    missing_missing = []
    boundary_missing = []
    contradictory = []
    for station in report["stations"]:
        for category in station["categories"]:
            causes = {cause["cause"] for cause in category["drift_causes"]}
            if category.get("duplicate_records", 0) > 0 and "duplicate_return_merged" not in causes:
                duplicate_missing.append((station["station"], category["category"]))
            if category.get("missing_records", 0) > 0 and "missing_observation" not in causes:
                missing_missing.append((station["station"], category["category"]))
            if (
                (
                    category.get("boundary_records", 0)
                    + category.get("extreme_records", 0)
                )
                > 0
                and "length_bin_shift" not in causes
            ):
                boundary_missing.append((station["station"], category["category"]))
            if (
                category["decision"] == "pending_recheck"
                and category["included_records"] > 0
                and category["denominator_weight"] != "0.000000000"
                and not category["reasons"]
            ):
                contradictory.append((station["station"], category["category"]))
    checker.check(
        f"{label} duplicate attribution",
        not duplicate_missing,
        {"missing": duplicate_missing[:8], "count": len(duplicate_missing)},
    )
    checker.check(
        f"{label} missing attribution",
        not missing_missing,
        {"missing": missing_missing[:8], "count": len(missing_missing)},
    )
    checker.check(
        f"{label} boundary attribution",
        not boundary_missing,
        {"missing": boundary_missing[:8], "count": len(boundary_missing)},
    )
    checker.check(
        f"{label} decision/attribution consistency",
        not contradictory
        and report["validation"]["decision_attribution_conflicts"] == 0,
        {"items": contradictory[:8], "count": len(contradictory)},
    )

    invalid_resample = []
    report_rows = {
        (station["station"], voyage["voyage"])
        for station in report["stations"]
        for voyage in station["voyages"]
    }
    for item in report["resample_list"]:
        if (item["station"], item["voyage"]) not in report_rows:
            invalid_resample.append(item)
        if not item["reasons"] or not item["categories"]:
            invalid_resample.append(item)
    checker.check(
        f"{label} targeted resample list",
        not invalid_resample,
        {"invalid": invalid_resample[:5], "count": len(invalid_resample)},
    )


def verify_prior_recheck(
    checker: Checker,
    binary: Path,
    specs: Path,
    ledger: Path,
    base_report_path: Path,
    out_dir: Path,
) -> None:
    old = load_json(base_report_path)
    old["methodology"]["methodology_version"] = "effective-length-v0"
    old["methodology"]["length_version"] = "effective-length-v0"
    prior_path = out_dir / "prior-old.json"
    prior_path.write_text(
        json.dumps(old, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    current_path = out_dir / "prior-current.json"
    completed = run_tool(
        binary,
        ledger,
        specs,
        current_path,
        "--previous-report",
        str(prior_path),
    )
    checker.check(
        "previous-report command",
        completed.returncode == 0,
        {"stderr": completed.stderr.strip()},
    )
    current = load_json(current_path)
    checker.check(
        "old methodology intervals marked pending recheck",
        current["methodology"]["prior"]["methodology_changed"] is True
        and current["methodology"]["prior"]["status"] == "pending_recheck_superseded"
        and current["methodology"]["stale_prior_marked"] is True
        and current["methodology"]["stale_result_returned"] is False
        and current["superseded_previous_intervals"]["status"] == "pending_recheck"
        and current["superseded_previous_intervals"]["count"] > 0,
        current["methodology"]["prior"],
    )


def measure_command(
    binary: Path, ledger: Path, specs: Path, out: Path, repeats: int = 3
) -> tuple[float, int]:
    elapsed_values: list[float] = []
    rss_values: list[int] = []
    time_binary = shutil.which("time") or "/usr/bin/time"
    for _ in range(repeats):
        with tempfile.NamedTemporaryFile() as stats:
            command = [
                time_binary,
                "-f",
                "%e %M",
                "-o",
                stats.name,
                str(binary),
                str(ledger),
                "--taxonomy",
                str(specs / "taxonomy.txt"),
                "--length-spec",
                str(specs / "length_spec.txt"),
                "--json",
                str(out),
                "--quiet",
            ]
            start = time.perf_counter()
            completed = subprocess.run(command, check=False, capture_output=True)
            elapsed = time.perf_counter() - start
            if completed.returncode != 0:
                raise RuntimeError(completed.stderr.decode("utf-8", "replace"))
            stats.seek(0)
            wall, rss = stats.read().decode().strip().split()
            elapsed_values.append(max(elapsed, float(wall)))
            rss_values.append(int(rss))
    return min(elapsed_values), max(rss_values)


def verify_performance(
    checker: Checker,
    binary: Path,
    specs: Path,
    base_ledger: Path,
    triple_ledger: Path,
    out_dir: Path,
) -> None:
    base_time, base_rss = measure_command(
        binary, base_ledger, specs, out_dir / "perf-base.json"
    )
    triple_time, triple_rss = measure_command(
        binary, triple_ledger, specs, out_dir / "perf-triple.json"
    )
    time_ratio = triple_time / base_time if base_time > 0 else math.inf
    memory_ratio = triple_rss / base_rss if base_rss > 0 else math.inf
    checker.check(
        "triple-scale runtime",
        time_ratio <= 2.2,
        {
            "base_seconds": base_time,
            "triple_seconds": triple_time,
            "ratio": time_ratio,
            "limit": 2.2,
        },
    )
    checker.check(
        "process peak RSS",
        triple_rss <= 512 * 1024 and memory_ratio <= 2.5,
        {
            "base_kib": base_rss,
            "triple_kib": triple_rss,
            "ratio": memory_ratio,
            "limit_kib": 512 * 1024,
        },
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args()
    root: Path = args.root.resolve()
    binary = root / "build" / "phyto_diagnose"
    corpus = root / "artifacts" / "corpus"
    out_dir = root / "artifacts" / "runs"
    out_dir.mkdir(parents=True, exist_ok=True)
    specs = corpus
    checker = Checker()

    reports: dict[str, Path] = {}
    for label, ledger in {
        "base": corpus / "base" / "ledger.csv",
        "half": corpus / "half" / "ledger.csv",
        "duplicate": corpus / "duplicate" / "ledger.csv",
        "boundary_without": corpus / "boundary" / "ledger_without.csv",
        "boundary_with": corpus / "boundary" / "ledger_with.csv",
        "triple": corpus / "triple" / "ledger.csv",
    }.items():
        out = out_dir / f"{label}.json"
        completed = run_tool(binary, ledger, specs, out)
        checker.check(
            f"{label} analysis command",
            completed.returncode == 0,
            {"stderr": completed.stderr.strip()},
        )
        reports[label] = out

    references = {}
    reference_ledgers = {
        "base": corpus / "base" / "ledger.csv",
        "half": corpus / "half" / "ledger.csv",
        "duplicate": corpus / "duplicate" / "ledger.csv",
        "boundary_without": corpus / "boundary" / "ledger_without.csv",
        "boundary_with": corpus / "boundary" / "ledger_with.csv",
        "triple": corpus / "triple" / "ledger.csv",
    }
    for label in ("base", "half", "duplicate", "boundary_without", "boundary_with", "triple"):
        reference_path = out_dir / f"{label}-reference.json"
        subprocess.run(
            [
                "python3",
                str(root / "tools" / "reference_oracle.py"),
                "--ledger",
                str(reference_ledgers[label]),
                "--out",
                str(reference_path),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        references[label] = load_json(reference_path)

    base = load_json(reports["base"])
    half = load_json(reports["half"])
    duplicate = load_json(reports["duplicate"])
    boundary_without = load_json(reports["boundary_without"])
    boundary_with = load_json(reports["boundary_with"])
    for label in ("base", "half", "duplicate", "boundary_without", "boundary_with", "triple"):
        verify_reference(checker, label, load_json(reports[label]), references[label])

    verify_stability(checker, base, half, "half-scale")
    verify_stability(checker, base, duplicate, "duplicate-registration")
    verify_order(
        checker,
        binary,
        specs,
        corpus / "base" / "ledger.csv",
        corpus / "base" / "ledger_shuffled.csv",
        out_dir,
    )
    verify_boundary(checker, boundary_without, boundary_with)
    for label in ("base", "duplicate", "boundary_with"):
        verify_attribution(checker, load_json(reports[label]), label)
    verify_prior_recheck(
        checker, binary, specs, corpus / "base" / "ledger.csv", reports["base"], out_dir
    )
    verify_performance(
        checker,
        binary,
        specs,
        corpus / "perf" / "base" / "ledger.csv",
        corpus / "perf" / "triple" / "ledger.csv",
        out_dir,
    )

    result = {
        "schema": "gsb.phyto-acceptance.v1",
        "passed": checker.failures == 0,
        "failure_count": checker.failures,
        "checks": checker.checks,
    }
    report_path = args.report or root / "artifacts" / "acceptance-report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if checker.failures:
        print(f"ACCEPTANCE FAILED: {checker.failures} check(s)")
        return 1
    print("ACCEPTANCE ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
