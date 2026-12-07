#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sorting_pipeline.pipeline import run_generate, run_main  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate data, run pipeline, audit, and verify")
    parser.add_argument("--config", default=str(ROOT / "config" / "pipeline.json"))
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--check-reproducibility", action="store_true")
    args = parser.parse_args()

    generation = run_generate(args.config, args.output_dir)
    result = run_main(args.config, args.output_dir)
    output_dir = result["output_dir"]
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "run_reference.py"),
            "--config",
            args.config,
            "--output-dir",
            str(output_dir),
            "--all",
        ],
        check=True,
    )
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "verify_acceptance.py"),
            "--config",
            args.config,
            "--output-dir",
            str(output_dir),
        ],
        check=True,
    )
    if args.check_reproducibility:
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "check_reproducibility.py"),
                "--config",
                args.config,
                "--output-dir",
                str(output_dir),
                "--repeat-dir",
                str(output_dir / "repro_repeat"),
            ],
            check=True,
        )
    summary = {
        "output_dir": str(output_dir),
        "seed": generation["seed"],
        "raw_components_sha256": generation["raw_components_sha256"],
        "n_valid": result["rejection"]["overall"]["n_valid_components"],
        "trust_rate": result["rejection"]["overall"]["trust_rate"],
        "interval_coverage": result["calibration"]["metrics"]["all_valid_components"]["coverage"],
        "misclassification_interception_rate": result["rejection"]["overall"][
            "misclassification_interception_rate"
        ],
        "reference_audit": str(output_dir / "reference" / "coverage_audit.json"),
        "verification": str(output_dir / "acceptance_verification.json"),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
