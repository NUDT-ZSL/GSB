"""Acceptance helper: cross-check the main pipeline against the reference.

Runs the independent nested-validation reference implementation on the same
deterministic dataset and asserts that every outer score, penalty flag and
split fingerprint matches, while confirming no outer held-out point ever
participates in inner selection.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from soil_ncv.config import load_config  # noqa: E402
from soil_ncv.generator import generate_dataset, write_dataset  # noqa: E402
from soil_ncv.loader import load_dataset  # noqa: E402
from soil_ncv.nested import run_nested_validation  # noqa: E402
from soil_ncv.reference import reference_outer_scores  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    args = parser.parse_args()

    config = load_config(args.config)
    dataset = generate_dataset(
        seed=config["seed"],
        n_points=config["n_points"],
        n_groups=config["n_groups"],
        n_horizons=config["n_horizons"],
    )
    data_path = PROJECT_ROOT / "outputs" / "verify_records.json"
    write_dataset(dataset, data_path, config["data_scale"])
    loaded = load_dataset(data_path)

    main_result = run_nested_validation(
        loaded["X"], loaded["feature_names"], config
    )
    reference = reference_outer_scores(
        loaded["X"], loaded["feature_names"], config
    )

    main_by_key = {
        entry["combo_key"]: entry for entry in main_result["combo_table"]
    }
    failures = []
    for reference_entry in reference["combo_table"]:
        key = (
            f"k={reference_entry['k']}|features="
            f"{','.join(reference_entry['feature_set'])}"
        )
        main_entry = main_by_key[key]
        if not np.allclose(
            main_entry["outer_scores"],
            reference_entry["outer_scores"],
            rtol=1e-12,
            atol=1e-12,
        ):
            failures.append(f"score mismatch for {key}")
        if main_entry["outer_penalized"] != reference_entry["outer_penalized"]:
            failures.append(f"penalty mismatch for {key}")

    for fold_id, fingerprint in reference["outer_fingerprints"].items():
        if fingerprint != main_result["outer_folds"][fold_id]["split_fingerprint"]:
            failures.append(f"fingerprint mismatch on fold {fold_id}")

    audit = main_result["leakage_audit"]
    if audit["any_held_out_in_inner_train"]:
        failures.append("held-out point found in inner training data")
    if audit["any_held_out_in_inner_validation"]:
        failures.append("held-out point found in inner validation data")
    if reference["leakage_found"]:
        failures.append("reference implementation detected leakage")

    summary = {
        "combinations_checked": len(reference["combo_table"]),
        "leakage_events_checked": reference["leakage_events_checked"],
        "failures": failures,
        "passed": not failures,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
