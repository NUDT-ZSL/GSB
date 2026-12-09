#!/usr/bin/env python3
"""Generate the deterministic synthetic ledger used by the acceptance run."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd


POPULATION_SIZES = [1000, 1200, 1600, 2000, 2500, 3000, 4000, 5000, 6000, 8000, 10000, 12000]
SAMPLE_SIZES = [20, 150, 170, 190, 210, 230, 250, 270, 290, 320, 370, 420]


def _quarter_label(index: int) -> str:
    # 12 historical quarters + current target.
    starts = (2023, 1)
    year = starts[0] + (starts[1] - 1 + index) // 4
    quarter = (starts[1] - 1 + index) % 4 + 1
    return f"{year}Q{quarter}"


def _truth_rates(stratum_index: int, quarter_index: int) -> float:
    if stratum_index == 0:
        return 0.005
    if stratum_index < 5:
        return 0.020
    return 0.010 if quarter_index < 8 else 0.045


def _change_quarter(stratum_index: int) -> str:
    return "2025Q1" if stratum_index >= 5 else ""


def _well_id(stratum_index: int, well_index: int) -> str:
    return f"A{stratum_index + 1:02d}-{well_index:06d}"


def _row(
    *,
    quarter: str,
    stratum: str,
    well_id: str,
    population_size: int,
    sampled: int,
    full_inspection: int,
    exceed: int,
    metric: float | None,
    threshold: float,
    method: str,
    true_change_quarter: str,
) -> dict:
    return {
        "quarter": quarter,
        "stratum": stratum,
        "well_id": well_id,
        "population_size": population_size,
        "sampled": sampled,
        "full_inspection": full_inspection,
        "exceed": exceed,
        "metric": "" if metric is None else round(metric, 5),
        "threshold": threshold,
        "lab_method": method,
        "true_change_quarter": true_change_quarter,
    }


def build_main_fixture(seed: int) -> tuple[pd.DataFrame, dict]:
    rng = np.random.default_rng(seed)
    quarter_labels = [_quarter_label(index) for index in range(13)]
    audit_quarters = {quarter_labels[7], quarter_labels[12]}
    rows: list[dict] = []
    truth: dict[str, dict] = {}

    for stratum_index, (population_size, sample_size) in enumerate(
        zip(POPULATION_SIZES, SAMPLE_SIZES)
    ):
        stratum = f"AQ-{stratum_index + 1:02d}"
        method = "IC" if stratum_index % 2 == 0 else "ICP-MS"
        threshold = 1.0
        change = _change_quarter(stratum_index)
        truth[stratum] = {
            "population_size": population_size,
            "sample_sizes": {},
            "proportions": {},
            "true_change_quarter": change or None,
        }
        for quarter_index, quarter in enumerate(quarter_labels):
            p = _truth_rates(stratum_index, quarter_index)
            events = int(round(p * population_size))
            truth[stratum]["sample_sizes"][quarter] = sample_size
            truth[stratum]["proportions"][quarter] = events / population_size

            if quarter in audit_quarters:
                for well_index in range(population_size):
                    exceed = 1 if well_index < events else 0
                    metric = (
                        threshold * (1.05 + 0.30 * rng.random())
                        if exceed
                        else threshold * (0.45 + 0.40 * rng.random())
                    )
                    rows.append(
                        _row(
                            quarter=quarter,
                            stratum=stratum,
                            well_id=_well_id(stratum_index, well_index),
                            population_size=population_size,
                            sampled=0,
                            full_inspection=1,
                            exceed=exceed,
                            metric=metric,
                            threshold=1.0,
                            method=method,
                            true_change_quarter=change,
                        )
                    )

            selected = rng.choice(population_size, size=sample_size, replace=False)
            sample_exceedances = int(
                rng.hypergeometric(events, population_size - events, sample_size)
            )
            exceed_flags = np.zeros(sample_size, dtype=np.int8)
            exceed_flags[:sample_exceedances] = 1
            rng.shuffle(exceed_flags)
            for position, well_index in enumerate(selected):
                exceed = int(exceed_flags[position])
                metric = (
                    threshold * (1.05 + 0.30 * rng.random())
                    if exceed
                    else threshold * (0.45 + 0.40 * rng.random())
                )
                missing_metric = (not exceed) and ((well_index + stratum_index) % 997 == 0)
                rows.append(
                    _row(
                        quarter=quarter,
                        stratum=stratum,
                        well_id=_well_id(stratum_index, int(well_index)),
                        population_size=population_size,
                        sampled=1,
                        full_inspection=0,
                        exceed=exceed,
                        metric=None if missing_metric else metric,
                        threshold=1.0,
                        method=method,
                        true_change_quarter=change,
                    )
                )

    frame = pd.DataFrame(rows)
    truth["fixture_seed"] = seed
    truth["target_quarter"] = quarter_labels[-1]
    truth["historical_quarters"] = quarter_labels[:-1]
    truth["audit_quarters"] = sorted(audit_quarters)
    return frame, truth


def build_edge_fixture(seed: int) -> tuple[pd.DataFrame, dict]:
    """Zero-event, missing-metric and single-well records with an audit prior."""

    rng = np.random.default_rng(seed + 17)
    rows: list[dict] = []
    quarters = ["2025Q4", "2026Q1"]
    definitions = [
        # name, N, true events, sample n, desired sample events
        ("EDGE-RARE", 200, 1, 1, 0),
        ("EDGE-ZERO", 200, 1, 5, 0),
        ("EDGE-SINGLE", 200, 1, 1, 1),
    ]
    for stratum, population_size, events, sample_size, desired_y in definitions:
        for quarter_index, quarter in enumerate(quarters):
            for well_index in range(population_size):
                exceed = 1 if well_index < events else 0
                metric = (
                    1.05 + 0.30 * rng.random()
                    if exceed
                    else 0.45 + 0.40 * rng.random()
                )
                rows.append(
                    _row(
                        quarter=quarter,
                        stratum=stratum,
                        well_id=f"{stratum}-{well_index:03d}",
                        population_size=population_size,
                        sampled=0,
                        full_inspection=1,
                        exceed=exceed,
                        metric=metric,
                        threshold=1.0,
                        method="IC",
                        true_change_quarter="",
                    )
                )
            selected = rng.choice(population_size, size=sample_size, replace=False)
            for position, well_index in enumerate(selected):
                exceed = 1 if quarter_index == 1 and position < desired_y else 0
                metric = None if stratum == "EDGE-RARE" else 0.8
                rows.append(
                    _row(
                        quarter=quarter,
                        stratum=stratum,
                        well_id=f"{stratum}-{int(well_index):03d}-S",
                        population_size=population_size,
                        sampled=1,
                        full_inspection=0,
                        exceed=exceed,
                        metric=metric,
                        threshold=1.0,
                        method="IC",
                        true_change_quarter="",
                    )
                )
    frame = pd.DataFrame(rows)
    truth = {
        "target_quarter": "2026Q1",
        "strata": {
            name: {
                "population_size": population_size,
                "true_proportion": events / population_size,
                "sample_size": sample_size,
            }
            for name, population_size, events, sample_size, _ in definitions
        },
    }
    return frame, truth


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="data/layered_ledger.csv.gz")
    parser.add_argument("--truth", default="data/fixture_truth.json")
    parser.add_argument("--edge-output", default="data/edge_cases.csv.gz")
    parser.add_argument("--edge-truth", default="data/edge_truth.json")
    parser.add_argument("--seed", type=int, default=20261209)
    args = parser.parse_args()

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    frame, truth = build_main_fixture(args.seed)
    frame.to_csv(output, index=False, compression="gzip")
    Path(args.truth).write_text(
        json.dumps(truth, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    edge_frame, edge_truth = build_edge_fixture(args.seed)
    edge_output = Path(args.edge_output)
    edge_output.parent.mkdir(parents=True, exist_ok=True)
    edge_frame.to_csv(edge_output, index=False, compression="gzip")
    Path(args.edge_truth).write_text(
        json.dumps(edge_truth, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    print(
        json.dumps(
            {
                "main_rows": len(frame),
                "main_file": str(output),
                "edge_rows": len(edge_frame),
                "edge_file": str(edge_output),
                "target_quarter": truth["target_quarter"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
