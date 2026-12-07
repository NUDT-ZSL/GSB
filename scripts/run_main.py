#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sorting_pipeline.pipeline import run_main  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Run sorting, calibration, rejection and ledger")
    parser.add_argument("--config", default=str(ROOT / "config" / "pipeline.json"))
    parser.add_argument("--output-dir", default=None)
    parser.add_argument(
        "--thresholds-json",
        default=None,
        help="Optional JSON object overriding interval_width_max/divergence_max/batch_trust_alert",
    )
    parser.add_argument("--width-max", type=float, default=None)
    parser.add_argument("--divergence-max", type=float, default=None)
    parser.add_argument("--trust-alert", type=float, default=None)
    args = parser.parse_args()

    overrides: dict[str, object] = {}
    if args.thresholds_json:
        with Path(args.thresholds_json).open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if "thresholds" in payload and isinstance(payload["thresholds"], dict):
            payload = payload["thresholds"]
        overrides.update(payload)
    if args.width_max is not None:
        overrides["interval_width_max"] = args.width_max
    if args.divergence_max is not None:
        overrides["divergence_max"] = args.divergence_max
    if args.trust_alert is not None:
        overrides["batch_trust_alert"] = args.trust_alert

    result = run_main(args.config, args.output_dir, overrides or None)
    summary = {
        "output_dir": str(result["output_dir"]),
        "seed": result["config"]["seed"],
        "n_valid_components": result["rejection"]["overall"]["n_valid_components"],
        "n_rejected": result["rejection"]["overall"]["n_rejected"],
        "trust_rate": result["rejection"]["overall"]["trust_rate"],
        "interval_coverage": result["calibration"]["metrics"]["all_valid_components"]["coverage"],
        "batches_flagged_for_extra_review": result["rejection"]["overall"][
            "batches_flagged_for_extra_review"
        ],
        "acceptance_checks_passed": result["acceptance"]["all_structural_checks_passed"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
