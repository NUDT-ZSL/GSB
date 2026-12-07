#!/usr/bin/env python3
"""Generate, adjudicate, and truth-verify all three acceptance scenarios."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from floodgate.generator import SCENARIO_SPECS, generate_scenario
from floodgate.runner import adjudicate_files
from floodgate.util import atomic_write_json
from floodgate.verify import verify_sample


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="samples")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--compact", action="store_true")
    args = parser.parse_args()
    output = Path(args.out)
    scenario_results = []
    for scenario, spec in SCENARIO_SPECS.items():
        seed = args.seed if args.seed is not None else int(spec["default_seed"])
        sample_dir = output / scenario
        decision_dir = sample_dir / "decision"
        generated = generate_scenario(
            scenario, seed, str(sample_dir), pretty=not args.compact
        )
        run = adjudicate_files(
            events_path=sample_dir / "events.jsonl",
            scaling_path=sample_dir / "scaling.json",
            ledger_path=sample_dir / "ledger.jsonl",
            out_dir=decision_dir,
        )
        acceptance = verify_sample(
            sample_dir=sample_dir,
            decision_dir=decision_dir,
            acceptance_out=sample_dir / "acceptance.json",
        )
        scenario_results.append(
            {
                "scenario": scenario,
                "seed": seed,
                "passed": acceptance["passed"],
                "failed_checks": acceptance["failed_check_names"],
                "event_count": generated["event_count"],
                "missing_interval_count": generated["missing_interval_count"],
                "run_id": run["run_id"],
                "ledger_appended": run["ledger_summary"]["appended_entries"],
                "decision_summary": run["report"]["summary"],
                "sample_dir": str(sample_dir),
                "decision_dir": str(decision_dir),
            }
        )
    summary = {
        "schema_version": 1,
        "passed": all(result["passed"] for result in scenario_results),
        "scenarios": scenario_results,
        "python_standard_library_only": True,
    }
    atomic_write_json(output / "acceptance_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

