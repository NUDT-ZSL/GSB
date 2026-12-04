"""Deterministic sample generation with committed truth data."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .config import validate_config
from .engine import simulate
from .replay import local_replay

DEFAULT_SEED = 20261205
GENERATOR_VERSION = 1


def generate_revision() -> dict[str, Any]:
    return {
        "description": "提升 C04 的顺位，并在第 6 轮追加一个无卡牌响应的触发来源",
        "recipe_rounds": [
            {
                "round": 6,
                "triggers": ["r6_finish", "r6_aux"],
            }
        ],
        "card_priorities": [
            {"card_id": "C04", "priority": 62}
        ],
    }


def generate_config(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    rng = random.Random(seed)
    initial_temperature = 80 + rng.randint(0, 2)
    initial_lightness = 91 + rng.randint(0, 2)
    preheat_temperature = 8 + rng.randint(0, 2)
    hard_heat_temperature = 58 + rng.randint(0, 3)
    hard_heat_lightness = -(22 + rng.randint(0, 2))
    airflow_temperature = -(10 + rng.randint(0, 2))
    recover_lightness = 32 + rng.randint(0, 3)
    drying_temperature = 24 + rng.randint(0, 2)
    boost_temperature = 88 + rng.randint(0, 4)
    cooling_temperature = -(30 + rng.randint(0, 3))
    finish_drop_temperature = -(10 + rng.randint(0, 2))

    cards = [
        {
            "id": "C01",
            "name": "装豆预热",
            "priority": 45,
            "activation": "active",
            "triggers": ["r1_preheat"],
            "prerequisites": [],
            "effects": [
                {"target": "temperature", "operation": "add", "value": preheat_temperature},
                {"target": "bean_lightness", "operation": "add", "value": 1},
            ],
            "stage_marks": ["loaded"],
            "emits": [],
        },
        {
            "id": "C02",
            "name": "脱水缓冲",
            "priority": 40,
            "activation": "active",
            "triggers": ["r2_heat"],
            "prerequisites": [
                {
                    "type": "state",
                    "key": "bean_lightness",
                    "operator": ">=",
                    "value": 80,
                }
            ],
            "effects": [
                {"target": "temperature", "operation": "add", "value": drying_temperature},
                {"target": "bean_lightness", "operation": "add", "value": -5},
            ],
            "stage_marks": ["drying"],
            "emits": [],
        },
        {
            "id": "C03",
            "name": "猛火冲突",
            "priority": 65,
            "activation": "active",
            "triggers": ["r2_heat"],
            "prerequisites": [
                {
                    "type": "state",
                    "key": "temperature",
                    "operator": "<=",
                    "value": 100,
                },
                {
                    "type": "state",
                    "key": "bean_lightness",
                    "operator": ">=",
                    "value": 80,
                },
            ],
            "effects": [
                {
                    "target": "temperature",
                    "operation": "add",
                    "value": hard_heat_temperature,
                },
                {
                    "target": "bean_lightness",
                    "operation": "add",
                    "value": hard_heat_lightness,
                },
            ],
            "stage_marks": ["drying"],
            "emits": ["r2_heat"],
        },
        {
            "id": "C04",
            "name": "风门回调",
            "priority": 65,
            "activation": "active",
            "triggers": ["r2_heat"],
            "prerequisites": [
                {
                    "type": "state",
                    "key": "temperature",
                    "operator": ">=",
                    "value": 100,
                }
            ],
            "effects": [
                {
                    "target": "temperature",
                    "operation": "add",
                    "value": airflow_temperature,
                },
                {"target": "bean_lightness", "operation": "add", "value": 2},
            ],
            "stage_marks": [],
            "emits": [],
        },
        {
            "id": "C05",
            "name": "回润拉温",
            "priority": 70,
            "activation": "active",
            "triggers": ["r3_recover"],
            "prerequisites": [
                {
                    "type": "state",
                    "key": "bean_lightness",
                    "operator": "<=",
                    "value": 75,
                }
            ],
            "effects": [
                {"target": "temperature", "operation": "add", "value": -5},
                {
                    "target": "bean_lightness",
                    "operation": "add",
                    "value": recover_lightness,
                },
            ],
            "stage_marks": ["drying"],
            "emits": [],
        },
        {
            "id": "C06",
            "name": "余热响应",
            "priority": 20,
            "activation": "response",
            "triggers": ["r2_heat"],
            "prerequisites": [
                {
                    "type": "state",
                    "key": "temperature",
                    "operator": ">=",
                    "value": 150,
                }
            ],
            "effects": [
                {"target": "temperature", "operation": "add", "value": 10},
                {"target": "bean_lightness", "operation": "add", "value": -10},
            ],
            "stage_marks": ["browning"],
            "emits": [],
        },
        {
            "id": "C07",
            "name": "一爆脉冲",
            "priority": 75,
            "activation": "active",
            "triggers": ["r4_boost"],
            "prerequisites": [
                {
                    "type": "state",
                    "key": "temperature",
                    "operator": ">=",
                    "value": 150,
                }
            ],
            "effects": [
                {
                    "target": "temperature",
                    "operation": "add",
                    "value": boost_temperature,
                },
                {"target": "bean_lightness", "operation": "add", "value": -12},
            ],
            "stage_marks": ["first_crack"],
            "emits": ["crack_response"],
        },
        {
            "id": "C08",
            "name": "一爆稳态",
            "priority": 55,
            "activation": "active",
            "triggers": ["r4_boost"],
            "prerequisites": [
                {"type": "mark", "mark": "first_crack", "min_count": 1}
            ],
            "effects": [
                {"target": "temperature", "operation": "add", "value": -5},
                {"target": "bean_lightness", "operation": "add", "value": 3},
            ],
            "stage_marks": ["development"],
            "emits": [],
        },
        {
            "id": "C09",
            "name": "发展期回拉",
            "priority": 35,
            "activation": "active",
            "triggers": ["r5_recover"],
            "prerequisites": [
                {
                    "type": "state",
                    "key": "temperature",
                    "operator": ">=",
                    "value": 200,
                },
                {"type": "mark", "mark": "first_crack", "min_count": 1},
            ],
            "effects": [
                {
                    "target": "temperature",
                    "operation": "add",
                    "value": cooling_temperature,
                },
                {"target": "bean_lightness", "operation": "add", "value": 8},
            ],
            "stage_marks": ["development"],
            "emits": [],
        },
        {
            "id": "C10",
            "name": "排湿补温",
            "priority": 25,
            "activation": "active",
            "triggers": ["r5_recover"],
            "prerequisites": [
                {
                    "type": "state",
                    "key": "bean_lightness",
                    "operator": "<=",
                    "value": 80,
                }
            ],
            "effects": [
                {"target": "temperature", "operation": "add", "value": 15},
                {"target": "bean_lightness", "operation": "add", "value": 2},
            ],
            "stage_marks": [],
            "emits": [],
        },
        {
            "id": "C11",
            "name": "收尾回温",
            "priority": 60,
            "activation": "active",
            "triggers": ["r6_finish"],
            "prerequisites": [
                {
                    "type": "state",
                    "key": "temperature",
                    "operator": ">=",
                    "value": 150,
                }
            ],
            "effects": [
                {
                    "target": "temperature",
                    "operation": "add",
                    "value": finish_drop_temperature,
                },
                {"target": "bean_lightness", "operation": "add", "value": -8},
            ],
            "stage_marks": ["development"],
            "emits": ["finish_signal"],
        },
    ]

    stages = [
        {
            "id": "drying",
            "name": "脱水期",
            "conditions": [
                {
                    "type": "state",
                    "key": "temperature",
                    "operator": ">=",
                    "value": 140,
                },
                {"type": "mark", "mark": "drying", "min_count": 1},
            ],
        },
        {
            "id": "browning",
            "name": "褐化期",
            "conditions": [
                {
                    "type": "state",
                    "key": "temperature",
                    "operator": ">=",
                    "value": 180,
                },
                {
                    "type": "state",
                    "key": "bean_lightness",
                    "operator": "<=",
                    "value": 85,
                },
                {"type": "mark", "mark": "browning", "min_count": 1},
            ],
        },
        {
            "id": "first_crack",
            "name": "一爆期",
            "conditions": [
                {"type": "mark", "mark": "first_crack", "min_count": 1},
                {
                    "type": "state",
                    "key": "temperature",
                    "operator": ">=",
                    "value": 200,
                },
                {
                    "type": "state",
                    "key": "bean_lightness",
                    "operator": "<=",
                    "value": 80,
                },
            ],
        },
        {
            "id": "development",
            "name": "发展期",
            "conditions": [
                {"type": "mark", "mark": "development", "min_count": 2},
                {
                    "type": "state",
                    "key": "temperature",
                    "operator": ">=",
                    "value": 180,
                },
            ],
        },
    ]

    return {
        "schema_version": 1,
        "state": {
            "temperature": initial_temperature,
            "bean_lightness": initial_lightness,
        },
        "bounds": {
            "temperature": {"min": 20, "max": 220},
            "bean_lightness": {"min": 20, "max": 100},
        },
        "cards": cards,
        "recipe": {
            "max_rounds": 6,
            "rounds": [
                {"round": 1, "triggers": ["r1_preheat"]},
                {"round": 2, "triggers": ["r2_heat"]},
                {"round": 3, "triggers": ["r3_recover"]},
                {"round": 4, "triggers": ["r4_boost"]},
                {"round": 5, "triggers": ["r5_recover"]},
                {"round": 6, "triggers": ["r6_finish"]},
            ],
        },
        "stages": stages,
    }


def _compact_stage_truth(stage_assessment: dict[str, Any]) -> dict[str, Any]:
    return {
        "final_stage": stage_assessment["final_stage"],
        "highest_achieved_stage": stage_assessment["highest_achieved_stage"],
        "stages": [
            {
                "stage_id": stage["stage_id"],
                "achieved": stage["achieved"],
                "first_achieved_round": stage["first_achieved_round"],
                "first_achieved_after_card_id": stage[
                    "first_achieved_after_card_id"
                ],
                "satisfied_at_final": stage["satisfied_at_final"],
                "conclusion": stage["conclusion"],
                "conditions": [
                    {
                        "field_path": condition["field_path"],
                        "first_satisfied_round": condition["first_satisfied_round"],
                        "first_satisfied_after_card_id": condition[
                            "first_satisfied_after_card_id"
                        ],
                        "satisfied_at_final": condition["satisfied_at_final"],
                    }
                    for condition in stage["conditions"]
                ],
            }
            for stage in stage_assessment["stages"]
        ],
    }


def _scenario_truth(simulation: dict[str, Any]) -> dict[str, Any]:
    deferrals = []
    conflicts = []
    mutexes = []
    clippings = []
    for round_record in simulation["rounds"]:
        for deferred in round_record["deferred_cards"]:
            deferrals.append(
                {
                    "round": round_record["round"],
                    "card_id": deferred["card_id"],
                    "cause_card_id": deferred["cause_card_id"],
                    "reason_code": deferred["reason_code"],
                    "retry_round": round_record["round"] + 1,
                }
            )
        for conflict in round_record["write_conflicts"]:
            if conflict["multiple_cards"]:
                conflicts.append(
                    {
                        "round": round_record["round"],
                        "target": conflict["target"],
                        "writer_card_ids": conflict["writer_card_ids"],
                        "intermediate_values": conflict["intermediate_values"],
                    }
                )
        mutexes.extend(
            {
                "round": round_record["round"],
                **mutex,
            }
            for mutex in round_record["response_mutex"]
        )
        for card in round_record["effective_cards"]:
            for transition in card["effects"]:
                if transition["clipped"]:
                    clippings.append(
                        {
                            "round": round_record["round"],
                            "card_id": card["card_id"],
                            "target": transition["target"],
                            "raw_after": transition["raw_after"],
                            "after": transition["after"],
                            "clip_side": transition["clip_side"],
                        }
                    )
    return {
        "deferrals": deferrals,
        "write_conflicts": conflicts,
        "active_response_mutex": mutexes,
        "clipping": clippings,
        "unconsumed_response_triggers": simulation[
            "unconsumed_response_triggers"
        ],
    }


def _assert_designed_scenarios(truth: dict[str, Any]) -> None:
    scenario = truth["scenario_truth"]
    deferral_pairs = {
        (item["round"], item["card_id"]) for item in scenario["deferrals"]
    }
    for expected in ((2, "C02"), (5, "C10")):
        if expected not in deferral_pairs:
            raise AssertionError(
                f"generator failed to produce designed deferral {expected}"
            )
    conflict_keys = {
        (item["round"], item["target"]) for item in scenario["write_conflicts"]
    }
    for expected in (
        (2, "temperature"),
        (2, "bean_lightness"),
        (4, "temperature"),
        (6, "temperature"),
    ):
        if expected not in conflict_keys:
            raise AssertionError(
                f"generator failed to produce designed conflict {expected}"
            )
    if not any(
        item["round"] == 2 and item["source"] == "r2_heat"
        for item in scenario["active_response_mutex"]
    ):
        raise AssertionError("generator failed to produce designed mutex")
    clip_pairs = {
        (item["round"], item["card_id"], item["target"])
        for item in scenario["clipping"]
    }
    for expected in (
        (3, "C05", "bean_lightness"),
        (4, "C07", "temperature"),
    ):
        if expected not in clip_pairs:
            raise AssertionError(
                f"generator failed to produce designed clipping {expected}"
            )
    if not scenario["unconsumed_response_triggers"]:
        raise AssertionError(
            "generator failed to produce unconsumed response triggers"
        )


def build_sample(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    config_raw = generate_config(seed)
    revision = generate_revision()
    config = validate_config(config_raw)
    outcome = simulate(config)
    simulation = outcome.to_dict()
    replay = local_replay(config, revision, baseline=outcome)

    truth: dict[str, Any] = {
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "expected_rounds": [
            {
                "round": round_record["round"],
                "recipe_triggers": round_record["recipe_triggers"],
                "effective_card_sequence": round_record[
                    "effective_card_sequence"
                ],
                "deferred_cards": [
                    {
                        "card_id": deferred["card_id"],
                        "cause_card_id": deferred["cause_card_id"],
                        "reason_code": deferred["reason_code"],
                        "retry_round": round_record["round"] + 1,
                    }
                    for deferred in round_record["deferred_cards"]
                ],
                "state_before": round_record["state_before"],
                "state_after": round_record["state_after"],
            }
            for round_record in simulation["rounds"]
        ],
        "expected_stage_assessment": _compact_stage_truth(
            simulation["stage_assessment"]
        ),
        "scenario_truth": _scenario_truth(simulation),
        "revision_truth": {
            "revision": revision,
            "affected_round": replay.affected_round,
            "expected_diff_count": len(replay.differences),
            "identical": not replay.differences,
            "stage_conclusion_match": replay.stage_conclusion_match,
        },
    }
    _assert_designed_scenarios(truth)
    return {
        "config": config_raw,
        "truth": truth,
        "revision": revision,
    }


def write_sample(
    output_dir: str | Path,
    seed: int = DEFAULT_SEED,
) -> dict[str, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    sample = build_sample(seed)
    config_path = output_path / "config.json"
    truth_path = output_path / "generator_truth.json"
    revision_path = output_path / "revision.json"
    config_path.write_text(
        json.dumps(sample["config"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    truth_path.write_text(
        json.dumps(sample["truth"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    revision_path.write_text(
        json.dumps(sample["revision"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "config": config_path,
        "truth": truth_path,
        "revision": revision_path,
    }
