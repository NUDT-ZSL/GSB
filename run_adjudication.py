#!/usr/bin/env python3
"""Entry point for deterministic combo adjudication."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from combo_engine import adjudicate, dump_json, load_scenario


SPLIT_OUTPUTS = {
    "state_transition_table": "state_transition_table.json",
    "state_transition_events": "state_transition_events.json",
    "run_plan": "run_plan.json",
    "hits": "hits.json",
    "input_results": "input_results.json",
    "buffer_log": "buffer_log.json",
    "buffer_events": "buffer_events.json",
    "transitions": "transitions.json",
    "attributions": "attributions.json",
    "correction_hints": "correction_hints.json",
    "truth_check": "truth_check.json",
}


def _write_state_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "student_id",
                "move_id",
                "run_id",
                "frame",
                "local_frame",
                "state",
                "primary_phase",
                "in_startup",
                "in_hit_window",
                "in_cancel_window",
                "in_recovery_window",
                "hit_received",
                "run_end_kind",
            ],
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row[key] for key in writer.fieldnames})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--moves", default="moves.json", help="move table JSON")
    parser.add_argument("--inputs", default="inputs.json", help="key sequence JSON")
    parser.add_argument("--out-dir", default="out", help="adjudication output directory")
    parser.add_argument(
        "--verify-replay",
        action="store_true",
        help="run the engine twice and require byte-equivalent canonical output",
    )
    args = parser.parse_args()

    scenario = load_scenario(args.moves, args.inputs)
    result = adjudicate(scenario)
    if args.verify_replay:
        replay = adjudicate(load_scenario(args.moves, args.inputs))
        left = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        right = json.dumps(replay, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if left != right:
            raise SystemExit("replay mismatch: adjudication is not deterministic")

    output_dir = Path(args.out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    dump_json(output_dir / "adjudication.json", result)
    for key, filename in SPLIT_OUTPUTS.items():
        dump_json(output_dir / filename, result[key])
    _write_state_csv(output_dir / "state_transition_table.csv", result["state_transition_table"])

    summary = result["summary"]
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    if not summary["truth_match"]:
        for mismatch in result["truth_check"]["mismatches"]:
            print("TRUTH_MISMATCH", json.dumps(mismatch, ensure_ascii=False))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

