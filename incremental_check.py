#!/usr/bin/env python3
"""Recompute one affected move interval and verify it against a full replay."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict

from combo_engine import dump_json, load_scenario
from incremental_engine import incremental_recompute


def build_patch(args: argparse.Namespace, scenario: Any) -> Dict[str, Any]:
    move = scenario.rules.moves[args.move]
    patch: Dict[str, Any] = {}
    if args.buffer_frames is not None:
        patch["buffer_frames"] = args.buffer_frames
    if args.recovery_frames is not None:
        patch["recovery_frames"] = args.recovery_frames
    if args.hit_start is not None or args.hit_end is not None:
        patch["hit_window"] = {
            "start": args.hit_start if args.hit_start is not None else move.hit_window.start,
            "end": args.hit_end if args.hit_end is not None else move.hit_window.end,
        }
    if args.cancel_start is not None or args.cancel_end is not None:
        patch["cancel_window"] = {
            "start": (
                args.cancel_start
                if args.cancel_start is not None
                else move.cancel_window.start
            ),
            "end": (
                args.cancel_end
                if args.cancel_end is not None
                else move.cancel_window.end
            ),
        }
    if args.transitions is not None:
        patch["transitions"] = [
            item.strip() for item in args.transitions.split(",") if item.strip()
        ]
    if not patch:
        raise SystemExit("at least one patch option is required")
    return patch


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--moves", default="moves.json")
    parser.add_argument("--inputs", default="inputs.json")
    parser.add_argument("--move", required=True, help="move id whose windows are adjusted")
    parser.add_argument("--hit-start", type=int)
    parser.add_argument("--hit-end", type=int)
    parser.add_argument("--buffer-frames", type=int)
    parser.add_argument("--recovery-frames", type=int)
    parser.add_argument("--cancel-start", type=int)
    parser.add_argument("--cancel-end", type=int)
    parser.add_argument("--transitions", help="comma-separated successor move ids")
    parser.add_argument("--out-dir", default="out-incremental")
    args = parser.parse_args()

    scenario = load_scenario(args.moves, args.inputs)
    patch = build_patch(args, scenario)
    result = incremental_recompute(scenario, args.move, patch)
    output = Path(args.out_dir)
    dump_json(output / "incremental_adjudication.json", result["incremental"])
    dump_json(output / "incremental_report.json", result["report"])
    dump_json(output / "full_mutated_adjudication.json", result["full_mutated"])
    print(json.dumps(result["report"], ensure_ascii=False, sort_keys=True))
    return 0 if result["report"]["matches_full"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

