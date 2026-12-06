"""Regenerate the deterministic sample scenario and its embedded expectations.

The scenario seed controls the reduction-source unit selection. All other
exercise data is fixed so the sample stays useful as a stable acceptance fixture.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harbor_sim.engine import compare_rules, simulate
from harbor_sim.expectations import (
    EXPECTED_FORMAT,
    extract_difference_contract,
    extract_run_contract,
)
from harbor_sim.loader import load_rules, parse_scenario


SEED = 20261206
SCENARIO_ID = f"harbor-training-{SEED}"
UNIT_IDS = ["pilot_alpha", "pilot_bravo", "harbor_control"]


def build_base_scenario() -> dict:
    rng = random.Random(SEED)
    source_units = [UNIT_IDS[rng.randrange(len(UNIT_IDS))] for _ in range(5)]
    return {
        "seed": SEED,
        "scenario_id": SCENARIO_ID,
        "generator": {
            "name": "make_sample",
            "version": 1,
            "seed": SEED,
            "source_unit_choices": source_units,
        },
        "units": [
            {
                "id": "pilot_alpha",
                "name": "引航员甲",
                "dispatch_slots": 1,
                "skills": [
                    {"skill": "channel_control", "remaining_cooldown": 1},
                    {"skill": "tug_assist", "current_charges": 2},
                    {"skill": "tug_standby", "remaining_cooldown": 0},
                    {"skill": "engine_order", "remaining_cooldown": 0},
                    {
                        "skill": "pilot_ladder",
                        "current_charges": 0,
                        "charge_recovery": [2, 3, 4],
                    },
                ],
            },
            {
                "id": "pilot_bravo",
                "name": "引航员乙",
                "dispatch_slots": 1,
                "skills": [
                    {"skill": "channel_control", "remaining_cooldown": 3},
                    {"skill": "tug_assist", "current_charges": 2},
                    {"skill": "engine_order", "remaining_cooldown": 2},
                ],
            },
            {
                "id": "harbor_control",
                "name": "航道管制席",
                "dispatch_slots": 0,
                "skills": [],
            },
        ],
        "skills": [
            {
                "id": "channel_control",
                "name": "航道管制",
                "base_cooldown": 5,
                "max_charges": 1,
                "charge_based": False,
                "initial_charges": 1,
                "reduction_cap": 2,
                "priority": 70,
                "reduction_sources": [
                    {
                        "id": "harbor_priority",
                        "source_unit": source_units[0],
                        "amount": 1,
                        "duration_segments": 3,
                        "start_turn": 1,
                    },
                    {
                        "id": "captain_override",
                        "source_unit": source_units[1],
                        "amount": 2,
                        "duration_segments": 2,
                        "start_turn": 2,
                    },
                ],
            },
            {
                "id": "tug_assist",
                "name": "拖轮协助",
                "base_cooldown": 4,
                "max_charges": 2,
                "charge_based": True,
                "initial_charges": 2,
                "reduction_cap": 1,
                "priority": 80,
                "shared_group": "tug_window",
                "reduction_sources": [
                    {
                        "id": "tug_escort_bonus",
                        "source_unit": source_units[2],
                        "amount": 1,
                        "duration_segments": 4,
                        "start_turn": 1,
                    }
                ],
            },
            {
                "id": "tug_standby",
                "name": "拖轮待命",
                "base_cooldown": 3,
                "max_charges": 1,
                "charge_based": False,
                "reduction_cap": 1,
                "priority": 50,
                "shared_group": "tug_window",
                "reduction_sources": [
                    {
                        "id": "harbor_tug_queue",
                        "source_unit": source_units[3],
                        "amount": 2,
                        "duration_segments": 2,
                        "start_turn": 3,
                    }
                ],
            },
            {
                "id": "engine_order",
                "name": "引航员自身技能",
                "base_cooldown": 2,
                "max_charges": 1,
                "charge_based": False,
                "priority": 60,
            },
            {
                "id": "pilot_ladder",
                "name": "引航员登离轮梯",
                "base_cooldown": 3,
                "max_charges": 3,
                "charge_based": True,
                "reduction_cap": 2,
                "priority": 40,
                "reduction_sources": [
                    {
                        "id": "bravo_safety_margin",
                        "source_unit": source_units[4],
                        "amount": 1,
                        "duration_segments": 3,
                        "start_turn": 1,
                    }
                ],
            },
        ],
        "turns": list(range(1, 9)),
        "requests": [
            {"turn": 1, "unit": "pilot_alpha", "skill": "tug_assist"},
            {"turn": 1, "unit": "pilot_alpha", "skill": "tug_standby"},
            {"turn": 1, "unit": "pilot_alpha", "skill": "tug_assist"},
            {"turn": 1, "unit": "pilot_alpha", "skill": "engine_order"},
            {"turn": 2, "unit": "pilot_alpha", "skill": "pilot_ladder"},
            {"turn": 3, "unit": "pilot_alpha", "skill": "channel_control"},
            {"turn": 4, "unit": "pilot_alpha", "skill": "channel_control"},
            {"turn": 4, "unit": "pilot_alpha", "skill": "engine_order"},
            {"turn": 4, "unit": "pilot_alpha", "skill": "tug_standby"},
            {"turn": 5, "unit": "pilot_alpha", "skill": "pilot_ladder"},
            {"turn": 6, "unit": "pilot_alpha", "skill": "channel_control"},
            {"turn": 6, "unit": "pilot_alpha", "skill": "tug_assist"},
            {"turn": 7, "unit": "pilot_alpha", "skill": "tug_standby"},
            {"turn": 7, "unit": "pilot_alpha", "skill": "engine_order"},
            {"turn": 8, "unit": "pilot_alpha", "skill": "channel_control"},
            {"turn": 8, "unit": "pilot_alpha", "skill": "engine_order"},
        ],
    }


def build_sample() -> dict:
    base = build_base_scenario()
    scenario = parse_scenario(base, source="generated-sample")
    rules_a = load_rules(ROOT / "data" / "rules_v1.json")
    rules_b = load_rules(ROOT / "data" / "rules_v2.json")
    expected = {
        "format": EXPECTED_FORMAT,
        "versions": {
            rules.version_id: extract_run_contract(simulate(scenario, rules).data)
            for rules in (rules_a, rules_b)
        },
        "differences": extract_difference_contract(
            compare_rules(scenario, rules_a, rules_b)
        ),
        "illegal_requests": [],
        "snapshot_turns": [2, 4, 6],
    }
    for rules in (rules_a, rules_b):
        run = simulate(scenario, rules)
        for frame in run.data["frames"]:
            for unit in frame["units"]:
                for item in unit["rejected_requests"]:
                    expected["illegal_requests"].append(
                        {
                            "version_id": rules.version_id,
                            "turn": frame["turn"],
                            "unit": unit["unit"],
                            "skill": item["skill"],
                            "reason": item["reason"],
                            "rule_clause": item["rule_clause"],
                        }
                    )
    base["expected"] = expected
    return base


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "data" / "sample_scenario.json"))
    args = parser.parse_args()
    sample = build_sample()
    Path(args.out).write_text(
        json.dumps(sample, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
