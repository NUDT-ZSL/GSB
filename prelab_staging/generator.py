"""Deterministic sample generation.

The scenario is structural and deliberately covers every required branch.  The
seed controls non-structural test data (cards, items and reservation numbers),
not the timing or adjudication cases, so the same seed always produces the same
complete fixture.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any


TEST_ITEMS = {
    "LAB-A": ["CBC", "CRP", "COAG", "LFT"],
    "LAB-B": ["URINE", "HBA1C", "ELECTROLYTE", "TROPONIN"],
    "LAB-C": ["TSH", "FT4", "VITD", "FERRITIN"],
}


SCENARIO: list[tuple[int, str, str, str | None]] = [
    (0, "application", "KEY-A-OLD", "missing"),
    (5, "application", "KEY-B-1", "missing"),
    (7, "application", "KEY-C-1", "missing"),
    (8, "application", "KEY-C-2", "missing"),
    (10, "application", "KEY-A-DIRECT-1", "present"),
    (15, "application", "KEY-B-2", "missing"),
    (20, "application", "KEY-B-CAP-1", "missing"),
    (20, "application", "KEY-A-MID", "missing"),
    (25, "completion", "KEY-B-1", None),
    (30, "application", "KEY-B-CAP-2", "missing"),
    (33, "completion", "KEY-B-CAP-1", None),
    (34, "completion", "KEY-B-CAP-2", None),
    (40, "completion", "KEY-C-1", None),
    (50, "application", "KEY-B-DIRECT-2", "present"),
    (55, "completion", "KEY-UNKNOWN", None),
    (60, "application", "KEY-A-DIRECT-2", "present"),
    (68, "completion", "KEY-C-2", None),
    (69, "application", "KEY-C-3", "missing"),
    (70, "application", "KEY-C-4", "missing"),
    (71, "completion", "KEY-C-3", None),
    (72, "completion", "KEY-C-4", None),
    (75, "application", "KEY-B-DIRECT-3", "present"),
    (76, "completion", "KEY-B-2", None),
    (120, "application", "KEY-A-DIRECT-3", "present"),
    (135, "application", "KEY-A-NEW", "missing"),
    (150, "completion", "KEY-A-MID", None),
    (160, "completion", "KEY-A-OLD", None),
    (170, "application", "KEY-A-HOLD", "missing"),
    (180, "application", "KEY-A-DIRECT-4", "present"),
    (181, "completion", "KEY-A-NEW", None),
]


POLICY_BUNDLE: dict[str, Any] = {
    "schema_version": 1,
    "logical_time_unit": "logical_second",
    "policies": [
        {
            "policy_id": "A-MINUTES-2",
            "department": "LAB-A",
            "revision": 1,
            "timeout": {"value": 2, "unit": "logical_minute"},
            "capacity": {
                "limit": 4,
                "count_mode": "active_only",
                "eviction_priority": "oldest_first",
            },
            "defaults": {
                "timeout": {"value": 90, "unit": "logical_second"},
                "capacity": {
                    "limit": 3,
                    "count_mode": "exclude_evicted",
                    "eviction_priority": "oldest_first",
                },
            },
        },
        {
            "policy_id": "A-SECONDS-45",
            "department": "LAB-A",
            "revision": 2,
            "timeout": {"value": 45, "unit": "logical_second"},
            "capacity": {
                "limit": 3,
                "count_mode": "active_only",
                "eviction_priority": "oldest_first",
            },
            "defaults": {
                "timeout": {"value": None, "unit": None},
                "capacity": {
                    "limit": None,
                    "count_mode": None,
                    "eviction_priority": None,
                },
            },
        },
        {
            "policy_id": "B-SECONDS-INCLUDE",
            "department": "LAB-B",
            "revision": 1,
            "timeout": {"value": 45, "unit": "logical_second"},
            "capacity": {
                "limit": 2,
                "count_mode": "include_evicted",
                "eviction_priority": "latest_first",
            },
            "defaults": {
                "timeout": {"value": 30, "unit": "logical_second"},
                "capacity": {
                    "limit": 2,
                    "count_mode": "include_evicted",
                    "eviction_priority": "latest_first",
                },
            },
        },
        {
            "policy_id": "B-SECONDS-INCLUDE-60",
            "department": "LAB-B",
            "revision": 2,
            "timeout": {"value": 60, "unit": "logical_second"},
            "capacity": {
                "limit": 3,
                "count_mode": "include_evicted",
                "eviction_priority": "latest_first",
            },
            "defaults": {
                "timeout": {"value": 45, "unit": "logical_second"},
                "capacity": {
                    "limit": 2,
                    "count_mode": "include_evicted",
                    "eviction_priority": "latest_first",
                },
            },
        },
        {
            "policy_id": "C-DEFAULTS",
            "department": "LAB-C",
            "revision": 1,
            "timeout": {"value": None, "unit": None},
            "capacity": {
                "limit": None,
                "count_mode": None,
                "eviction_priority": None,
            },
            "defaults": {
                "timeout": {"value": 1, "unit": "logical_minute"},
                "capacity": {
                    "limit": 1,
                    "count_mode": "active_only",
                    "eviction_priority": "oldest_first",
                },
            },
        },
    ],
    "initial_policies": {
        "LAB-A": "A-MINUTES-2",
        "LAB-B": "B-SECONDS-INCLUDE",
        "LAB-C": "C-DEFAULTS",
    },
    "switches": [
        {
            "switch_id": "SW-A-130",
            "logical_time": 130,
            "sequence": 0,
            "department": "LAB-A",
            "policy_id": "A-SECONDS-45",
            "reason": "department changed from two logical minutes to 45 seconds",
        },
        {
            "switch_id": "SW-B-61",
            "logical_time": 61,
            "sequence": 0,
            "department": "LAB-B",
            "policy_id": "B-SECONDS-INCLUDE-60",
            "reason": "extend B timeout before the next expiration scan",
        },
    ],
}


def _json_dump(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def generate_data(out_dir: str | Path, seed: int = 20261130) -> dict[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    events: list[dict[str, Any]] = []
    application_number = 0
    for sequence, (logical_time, event_type, key, reservation_mode) in enumerate(
        SCENARIO, start=1
    ):
        event_id = f"EVT-{sequence:04d}"
        if event_type == "completion":
            events.append(
                {
                    "event_id": event_id,
                    "type": "completion",
                    "logical_time": logical_time,
                    "sequence": sequence,
                    "message_key": key,
                    "reservation_no": f"RSV-FILL-{rng.randrange(100000, 999999)}",
                }
            )
            continue

        application_number += 1
        department = key.split("-")[1]
        department = {"A": "LAB-A", "B": "LAB-B", "C": "LAB-C"}[department]
        patient_card = f"CARD-{rng.randrange(10000000, 99999999)}"
        test_item = rng.choice(TEST_ITEMS[department])
        reservation_no = None
        if reservation_mode == "present":
            reservation_no = f"RSV-{rng.randrange(100000, 999999)}"
        events.append(
            {
                "event_id": event_id,
                "type": "application",
                "logical_time": logical_time,
                "sequence": sequence,
                "message_key": key,
                "application_no": f"APP-{application_number:04d}",
                "patient_card": patient_card,
                "test_item": test_item,
                "department": department,
                "reservation_no": reservation_no,
            }
        )

    messages_path = out / "messages.jsonl"
    messages_path.write_text(
        "".join(
            json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
            for event in events
        ),
        encoding="utf-8",
    )
    policies_path = out / "policies.json"
    _json_dump(policies_path, POLICY_BUNDLE)

    scenario = {
        "seed": seed,
        "message_count": len(events),
        "application_count": application_number,
        "completion_count": len(events) - application_number,
        "coverage": [
            "logical-second and logical-minute timeout normalization",
            "policy/default/global field provenance",
            "immediate publication without a bucket slot",
            "exact timeout boundary retained",
            "timeout eviction and capacity eviction kept as separate ledgers",
            "active-only and include-evicted capacity semantics",
            "oldest-priority active capacity replacement",
            "matched, late, evicted and unknown completion messages",
            "policy switch with KEPT_TO_EXPIRED and EXPIRED_TO_KEPT changes",
            "publication positions ordered by original application arrival",
            "one still-staged application at the diagnostic horizon",
        ],
    }
    _json_dump(out / "scenario.json", scenario)
    return {
        "messages": str(messages_path),
        "policies": str(policies_path),
        "scenario": str(out / "scenario.json"),
    }
