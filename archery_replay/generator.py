from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any


DEFAULT_SEED = 42
DEFAULT_OVERFLOW_THRESHOLD = 12


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    path.write_text(text + "\n", encoding="utf-8")


def build_scenario(seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    prep = 3 + rng.randrange(0, 2)
    aim = 1 + rng.randrange(0, 2)
    b1_recovery = 18 + rng.randrange(0, 3)
    c1_recovery = 20 + rng.randrange(0, 2)

    members = [
        {
            "member_id": "A01",
            "prep_duration": prep,
            "aim_duration": aim,
            "recovery_amount": 4,
            "initial_action_value": 6,
            "priority": 1,
        },
        {
            "member_id": "A02",
            "prep_duration": prep,
            "aim_duration": aim,
            "recovery_amount": 4,
            "initial_action_value": 6,
            "priority": 2,
        },
        {
            "member_id": "B01",
            "prep_duration": prep + 1,
            "aim_duration": aim + 1,
            "recovery_amount": b1_recovery,
            "initial_action_value": 9,
            "priority": 3,
        },
        {
            "member_id": "B02",
            "prep_duration": 6,
            "aim_duration": 2,
            "recovery_amount": 7,
            "initial_action_value": 5,
            "priority": 4,
        },
        {
            "member_id": "C01",
            "prep_duration": 3,
            "aim_duration": 1,
            "recovery_amount": c1_recovery,
            "initial_action_value": 10,
            "priority": 5,
        },
        {
            "member_id": "Z01",
            "prep_duration": 0,
            "aim_duration": 1,
            "recovery_amount": 0,
            "initial_action_value": 0,
            "priority": 9,
        },
    ]

    tie_release = 2 + prep + aim
    critical_declared = 5
    critical_release = critical_declared + prep + aim
    uninterruptible_declared = 10
    uninterruptible_release = uninterruptible_declared + 6 + 2

    actions = [
        {
            "action_id": "ACT-Z01-PRE",
            "member_id": "Z01",
            "declared_at": 0,
            "required_action_value": 0,
            "prerequisite": None,
            "interruptible": True,
            "rush_priority": None,
        },
        {
            "action_id": "ACT-A01-TIE",
            "member_id": "A01",
            "declared_at": 2,
            "required_action_value": 10,
            "prerequisite": None,
            "interruptible": True,
            "rush_priority": None,
        },
        {
            "action_id": "ACT-A02-TIE",
            "member_id": "A02",
            "declared_at": 2,
            "required_action_value": 10,
            "prerequisite": None,
            "interruptible": True,
            "rush_priority": 0,
        },
        {
            "action_id": "ACT-A02-CRITICAL",
            "member_id": "A02",
            "declared_at": critical_declared,
            "required_action_value": 10,
            "prerequisite": None,
            "interruptible": True,
            "rush_priority": None,
        },
        {
            "action_id": "ACT-B02-LOCKED",
            "member_id": "B02",
            "declared_at": uninterruptible_declared,
            "required_action_value": 10,
            "prerequisite": None,
            "interruptible": False,
            "rush_priority": None,
        },
        {
            "action_id": "ACT-B01-OVERFLOW",
            "member_id": "B01",
            "declared_at": 6,
            "required_action_value": 9 + b1_recovery,
            "prerequisite": None,
            "interruptible": True,
            "rush_priority": None,
        },
        {
            "action_id": "ACT-C01-OVERFLOW",
            "member_id": "C01",
            "declared_at": 7,
            "required_action_value": 10 + c1_recovery,
            "prerequisite": None,
            "interruptible": True,
            "rush_priority": None,
        },
    ]

    events = [
        {
            "event_id": "EV-RUSH-A02",
            "type": "rush",
            "time": tie_release,
            "member_id": "A02",
            "note": "A02 在并列时刻声明抢射",
        },
        {
            "event_id": "EV-STOP-CRITICAL",
            "type": "coach_stop",
            "time": critical_release - 1,
            "member_id": "A02",
            "note": "叫停恰好落在 A02 可打断动作出手前一时刻",
        },
        {
            "event_id": "EV-STOP-LOCKED",
            "type": "coach_stop",
            "time": uninterruptible_release - 1,
            "member_id": "B02",
            "note": "叫停落在 B02 不可打断帧内",
        },
    ]

    revised_members = [dict(item) for item in members]
    for item in revised_members:
        if item["member_id"] == "A01":
            item["prep_duration"] = max(1, item["prep_duration"] - 2)
        if item["member_id"] == "B01":
            item["recovery_amount"] = item["recovery_amount"] + 2
            item["overflow_threshold"] = 10

    revision = {
        "version": 2,
        "changes": {
            "A01": {"prep_duration": revised_members[0]["prep_duration"]},
            "B01": {
                "recovery_amount": revised_members[2]["recovery_amount"],
                "overflow_threshold": 10,
            },
        },
        "note": "缩短 A01 起射准备时长；提高 B01 体力恢复量并降低其溢出阈值",
    }

    coverage = {
        "tie_action_value": ["ACT-A01-TIE", "ACT-A02-TIE"],
        "critical_stop_before_release": {
            "action_id": "ACT-A02-CRITICAL",
            "stop_time": critical_release - 1,
            "release_time": critical_release,
        },
        "uninterruptible_stop": {
            "action_id": "ACT-B02-LOCKED",
            "stop_time": uninterruptible_release - 1,
            "release_time": uninterruptible_release,
        },
        "overflow_actions": ["ACT-B01-OVERFLOW", "ACT-C01-OVERFLOW"],
    }

    return {
        "config": {
            "seed": seed,
            "default_overflow_threshold": DEFAULT_OVERFLOW_THRESHOLD,
            "generator": "archery_replay.generator",
            "coverage": coverage,
        },
        "members_v1": members,
        "members_v2": revised_members,
        "actions": actions,
        "events": events,
        "revision": revision,
    }


def generate_scenario_files(seed: int, data_dir: str | Path) -> dict[str, Any]:
    data_dir = Path(data_dir)
    payload = build_scenario(seed)
    _write_json(data_dir / "config.json", payload["config"])
    _write_json(data_dir / "members_v1.json", payload["members_v1"])
    _write_json(data_dir / "members_v2.json", payload["members_v2"])
    _write_json(data_dir / "actions.json", payload["actions"])
    _write_json(data_dir / "events.json", payload["events"])
    _write_json(data_dir / "revision.json", payload["revision"])
    return payload
