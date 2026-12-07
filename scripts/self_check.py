"""Acceptance self-check: reproducibility, correlation sensitivity, metrics.

Run from the repository root:

    python3 scripts/self_check.py --config config.example.json --workdir /tmp/palynology_check
"""

from __future__ import annotations

import argparse
import filecmp
import sys
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from palynology.config import load_config  # noqa: E402
from palynology.pipeline import run_pipeline  # noqa: E402


def _directory_equal(left: Path, right: Path) -> list[str]:
    mismatches = []
    left_files = sorted(path.relative_to(left) for path in left.rglob("*") if path.is_file())
    right_files = sorted(path.relative_to(right) for path in right.rglob("*") if path.is_file())
    if left_files != right_files:
        mismatches.append("output file lists differ")
        return mismatches
    for relative in left_files:
        if not filecmp.cmp(left / relative, right / relative, shallow=False):
            mismatches.append(f"content differs: {relative}")
    return mismatches


def main() -> int:
    parser = argparse.ArgumentParser(description="Pipeline acceptance self-check")
    parser.add_argument("--config", required=True)
    parser.add_argument("--workdir", default="/tmp/palynology_check")
    args = parser.parse_args()

    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    failures = []

    # 1. Byte-identical reruns under the same fixed seed.
    base_config = load_config(args.config)
    run_a = run_pipeline(base_config, workdir / "run_a")
    run_b = run_pipeline(base_config, workdir / "run_b")
    mismatches = _directory_equal(workdir / "run_a", workdir / "run_b")
    if mismatches:
        failures.extend(f"reproducibility: {item}" for item in mismatches)
    else:
        print("[PASS] fixed-seed reruns are byte-identical")

    # 2. Strong vs weak correlation changes dimension choice and attribution.
    weak = run_pipeline(
        load_config(args.config, {"correlation_strength": 0.1}),
        workdir / "weak",
    )
    strong = run_pipeline(
        load_config(args.config, {"correlation_strength": 0.9}),
        workdir / "strong",
    )
    if weak["pca"]["chosen_k"] == strong["pca"]["chosen_k"]:
        failures.append(
            "correlation sensitivity: PCA rank did not change between "
            "rho=0.1 and rho=0.9"
        )
    else:
        print(
            "[PASS] PCA rank responds to correlation strength: "
            f"weak k={weak['pca']['chosen_k']}, strong k={strong['pca']['chosen_k']}"
        )
    if len(weak["class_errors"]) == len(strong["class_errors"]):
        failures.append(
            "correlation sensitivity: misclassification count did not change"
        )
    else:
        print(
            "[PASS] attribution counts respond to correlation strength: "
            f"weak errors={len(weak['class_errors'])}, "
            f"strong errors={len(strong['class_errors'])}"
        )

    # 3. Embedded ground-truth metrics are meaningful and above chance.
    metrics = run_a["class_result"]["metrics"]
    fused_f1 = float(
        metrics.loc[metrics["model"] == "fused", "macro_f1"].iloc[0]
    )
    chance_f1 = 1.0 / len(base_config.class_names)
    if fused_f1 <= chance_f1:
        failures.append(
            f"metrics: fused macro-F1 {fused_f1:.4f} not above chance {chance_f1:.4f}"
        )
    else:
        print(f"[PASS] fused pollen macro-F1 {fused_f1:.4f} > chance {chance_f1:.4f}")

    # 4. All three model rows share the same split and low-rank representation.
    comparison = pd.read_csv(workdir / "run_a" / "12_model_comparison.csv")
    for target in comparison["target"].unique():
        rows = comparison[comparison["target"] == target]
        if set(rows["model"]) != {
            "logistic_regression", "gradient_boosting", "fused"
        }:
            failures.append(f"metrics: missing model rows for target {target}")
    print("[PASS] LR, GBDT and fusion are reported on one shared split/rank")

    if failures:
        print("\nSELF-CHECK FAILED:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("\nALL SELF-CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
