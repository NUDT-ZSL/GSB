from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import Any


TOPIC_ALIASES = {
    "版本校勘": "版本校勘",
    "校勘": "版本校勘",
    "历史源流": "历史源流",
    "源流": "历史源流",
    "文本异文": "文本异文",
    "异文": "文本异文",
    "刊刻工艺": "刊刻工艺",
    "刻工": "刊刻工艺",
    "译注比较": "译注比较",
    "译本比较": "译注比较",
}

VERSION_SEEDS = [
    ("V001", ["源流", "异文"], 1592, 412),
    ("V002", ["历史源流"], 1621, 356),
    ("V003", ["历史源流", "校勘"], 1588, 507),
    ("V004", ["译本比较", "文本异文"], 1875, 620),
    ("V005", ["译注比较"], 1902, 388),
    ("V006", ["异文"], 1700, 288),
    ("V007", ["刻工"], 1665, 245),
    ("V008", ["刊刻工艺", "源流"], 1730, 330),
    ("V009", ["版本校勘"], 1810, 199),
    ("V010", ["校勘", "异文"], 1845, 275),
    ("V011", ["译注比较", "版本校勘"], 1920, 452),
    ("V012", ["刻工"], 1680, 210),
]


def _iso(base: datetime, offset_seconds: float) -> str:
    moment = base + timedelta(seconds=offset_seconds)
    if moment.microsecond:
        return moment.isoformat(timespec="microseconds").replace("+00:00", "Z")
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _event(
    event_id: str,
    session_id: str,
    version_id: str,
    action_type: str,
    timestamp: str,
    search_term: str,
    topic: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": event_id,
        "session_id": session_id,
        "version_id": version_id,
        "action_type": action_type,
        "timestamp": timestamp,
        "search_term": search_term,
    }
    if topic is not None:
        payload["topic"] = topic
    return payload


def generate_dataset(seed: int = 20261207) -> dict[str, Any]:
    """Create a fixed-seed sample with an embedded preference-switch truth."""

    rng = random.Random(seed)
    versions: list[dict[str, Any]] = []
    for version_id, tags, year, pages in VERSION_SEEDS:
        year_jitter = rng.randint(-4, 4)
        page_jitter = rng.randint(-18, 18)
        versions.append(
            {
                "version_id": version_id,
                "topic_tags": list(tags),
                "manuscript_year": year + year_jitter,
                "page_count": max(1, pages + page_jitter),
            }
        )

    versions.append(
        {
            "version_id": "V003",
            "topic_tags": ["历史源流", "版本校勘"],
            "manuscript_year": 1500,
            "page_count": 999,
        }
    )
    versions.append(
        {
            "version_id": "V099",
            "topic_tags": ["秘藏主题"],
            "manuscript_year": 1800,
            "page_count": 100,
        }
    )

    batch_1_start = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
    batch_2_start = datetime(2026, 1, 6, 10, 0, tzinfo=timezone.utc)

    events: list[dict[str, Any]] = []
    history_schedule = [
        ("V002", "view", 0, "源流", "历史源流"),
        ("V001", "search", 60, "源流版本", "历史源流"),
        ("V003", "view", 120, "校勘源流", "历史源流"),
        ("V001", "search", 180, "源流考", "历史源流"),
        ("V002", "annotate", 240, "源流批注", "历史源流"),
        ("V003", "compare", 300, "源流对读", "历史源流"),
    ]
    for index, (version_id, action, offset, term, topic) in enumerate(
        history_schedule, start=1
    ):
        events.append(
            _event(
                f"S1-H{index:02d}",
                "batch-1-history-to-translation",
                version_id,
                action,
                _iso(batch_1_start, offset),
                term,
                topic,
            )
        )

    translation_versions = ["V004", "V005", "V011", "V005", "V004", "V005"]
    translation_offsets = [900 + index * 45 for index in range(11)]
    for index, (version_id, offset) in enumerate(
        zip(translation_versions + ["V005"] * 5, translation_offsets), start=1
    ):
        events.append(
            _event(
                f"S1-T{index:02d}",
                "batch-1-history-to-translation",
                version_id,
                "search" if index % 3 else "compare",
                _iso(batch_1_start, offset),
                "译本比较",
                "译注比较",
            )
        )

    events.append(
        _event(
            "S1-ALIAS",
            "batch-1-history-to-translation",
            "V004",
            "view",
            _iso(batch_1_start, 870),
            "译本比较",
        )
    )

    batch_2_early = [
        ("V005", "search", 0, "译本比较", "译注比较"),
        ("V011", "view", 45, "译注校勘", "译注比较"),
        ("V005", "search", 90, "译本比较", "译注比较"),
    ]
    for index, (version_id, action, offset, term, topic) in enumerate(
        batch_2_early, start=1
    ):
        events.append(
            _event(
                f"S2-T{index:02d}",
                "batch-2-late-print",
                version_id,
                action,
                _iso(batch_2_start, offset),
                term,
                topic,
            )
        )
    for index, offset in enumerate(
        [1500 + step * 45 for step in range(9)], start=1
    ):
        version_id = ["V007", "V012", "V008", "V007", "V012", "V007", "V012", "V007", "V012"][index - 1]
        events.append(
            _event(
                f"S2-P{index:02d}",
                "batch-2-late-print",
                version_id,
                "search" if index % 3 else "annotate",
                _iso(batch_2_start, offset),
                "刻工",
                "刊刻工艺",
            )
        )

    events.extend(
        [
            _event(
                "ERR-VERSION",
                "batch-1-history-to-translation",
                "V999",
                "view",
                _iso(batch_1_start, 400),
                "源流",
                "历史源流",
            ),
            _event(
                "ERR-TOPIC",
                "batch-1-history-to-translation",
                "V001",
                "view",
                _iso(batch_1_start, 420),
                "秘传主题",
                "秘传主题",
            ),
            _event(
                "ERR-ACTION",
                "batch-1-history-to-translation",
                "V002",
                "delete",
                _iso(batch_1_start, 450),
                "源流",
                "历史源流",
            ),
            _event(
                "ERR-TIME",
                "batch-1-history-to-translation",
                "V002",
                "view",
                "not-a-time",
                "源流",
                "历史源流",
            ),
            _event(
                "ERR-SESSION",
                "batch-missing",
                "V001",
                "view",
                _iso(batch_1_start, 480),
                "源流",
                "历史源流",
            ),
        ]
    )
    events.sort(
        key=lambda item: (
            0 if item["session_id"].startswith("batch-1") else 1,
            item["timestamp"],
        )
    )

    return {
        "generator": {
            "seed": seed,
            "name": "preference-switch-fixture",
            "deterministic": True,
        },
        "topic_aliases": dict(TOPIC_ALIASES),
        "versions": versions,
        "action_weights": {
            "view": 1.0,
            "search": 1.8,
            "annotate": 2.5,
            "compare": 2.2,
            "export": 0.8,
        },
        "increment_tau_seconds": 180.0,
        "recommendation_weights": {
            "interest": 0.6,
            "similarity": 0.4,
        },
        "tie_threshold": 0.05,
        "top_n": 3,
        "retained_topic_threshold": 0.01,
        "sessions": [
            {
                "session_id": "batch-1-history-to-translation",
                "batch_index": 1,
                "started_at": _iso(batch_1_start, 0),
                "initial_weights": {
                    "历史源流": 2.6,
                    "版本校勘": 0.25,
                    "译注比较": 0.0,
                },
                "half_life_seconds": 600.0,
                "truth": {
                    "dominant_topics": ["译注比较"],
                    "first_version_id": "V005",
                    "top_version_ids": ["V005", "V011", "V004"],
                    "crossover_to_topic": "译注比较",
                },
            },
            {
                "session_id": "batch-2-late-print",
                "batch_index": 2,
                "started_at": _iso(batch_2_start, 0),
                "initial_weights": {
                    "译注比较": 2.0,
                    "历史源流": 1.8,
                    "刊刻工艺": 0.15,
                },
                "half_life_seconds": 300.0,
                "compare_to_session_id": "batch-1-history-to-translation",
                "truth": {
                    "dominant_topics": ["刊刻工艺"],
                    "first_version_id": "V007",
                    "top_version_ids": ["V007", "V012", "V008"],
                    "crossover_to_topic": "刊刻工艺",
                },
            },
        ],
        "events": events,
        "incremental_case": {
            "session_id": "batch-1-history-to-translation",
            "base_event_count": 14,
            "note": "前 14 条有效事件作为基线，其余有效事件作为新操作追加",
        },
    }
