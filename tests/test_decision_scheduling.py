from __future__ import annotations

import numpy as np

from irrigation.config import build_default_config
from irrigation.decision import decide_zone
from irrigation.scheduling import build_schedule


def _zone():
    return build_default_config(days=5)["zones"][0]


def test_low_confidence_marks_review_and_never_definite():
    zone = _zone()
    posterior = np.array(
        [
            [0.40, 0.35, 0.25],
            [0.95, 0.04, 0.01],
            [0.02, 0.95, 0.03],
            [0.01, 0.03, 0.96],
        ]
    )
    dates = [f"2024-04-0{i}" for i in range(1, 5)]
    contexts = [
        {
            "any_missing_or_rejected": False,
            "in_missing_run": False,
            "run_length": 0,
            "days_since_last_missing": None,
            "days_until_next_missing": None,
        }
        for _ in dates
    ]
    params = {"emission_means_physical": [0.14, 0.27, 0.39]}
    decisions = decide_zone(
        zone,
        posterior,
        dates,
        {"confidence_floor": 0.58, "missing_context_radius_days": 3},
        contexts,
        params,
    )
    assert decisions["daily"][0]["level"] == "REVIEW"
    assert decisions["daily"][0]["definite"] is False
    assert decisions["daily"][0]["provisional_level"]
    assert decisions["daily"][1]["level"] == "HIGH"
    assert decisions["daily"][2]["level"] == "MEDIUM"
    assert decisions["daily"][3]["level"] == "LOW"


def test_review_schedule_never_recommends_water():
    config = build_default_config(days=5)
    decisions = {
        "Z1": {
            "zone_id": "Z1",
            "daily": [
                {
                    "date": "2024-04-05",
                    "level": "REVIEW",
                    "confidence": 0.42,
                    "review_required": True,
                    "expected_moisture_physical": 0.18,
                }
            ],
        },
        "Z2": {
            "zone_id": "Z2",
            "daily": [
                {
                    "date": "2024-04-05",
                    "level": "HIGH",
                    "confidence": 0.99,
                    "review_required": False,
                    "expected_moisture_physical": 0.15,
                }
            ],
        },
        "Z3": {
            "zone_id": "Z3",
            "daily": [
                {
                    "date": "2024-04-05",
                    "level": "LOW",
                    "confidence": 0.95,
                    "review_required": False,
                    "expected_moisture_physical": 0.47,
                }
            ],
        },
        "Z4": {
            "zone_id": "Z4",
            "daily": [
                {
                    "date": "2024-04-05",
                    "level": "MEDIUM",
                    "confidence": 0.90,
                    "review_required": False,
                    "expected_moisture_physical": 0.26,
                }
            ],
        },
    }
    schedule = build_schedule(
        {**config, "dates": [f"2024-04-0{i}" for i in range(1, 6)]},
        decisions,
        {zone_id: [] for zone_id in decisions},
    )
    review_item = next(
        item for item in schedule["items"] if item["zone_id"] == "Z1"
    )
    assert review_item["recommended_net_mm"] == 0.0
    assert review_item["action"].startswith("先人工复核")
    assert schedule["items"][0]["zone_id"] == "Z2"
