from __future__ import annotations

import csv
import io
from pathlib import Path

from isolation_replay.generator import render_dataset


ROOT = Path(__file__).resolve().parents[1]


def test_same_seed_config_renders_byte_identical_dataset(config) -> None:
    first = render_dataset(config)
    second = render_dataset(config)
    assert first == second
    assert first["requests"] == (ROOT / "data" / "requests.csv").read_text(
        encoding="utf-8"
    )


def test_generated_requests_cover_required_scenarios(config) -> None:
    rendered = render_dataset(config)
    rows = list(csv.DictReader(io.StringIO(rendered["requests"])))
    scenarios = {row["scenario"] for row in rows}
    assert {
        "legal_subscription",
        "cross_team_subscription",
        "unauthorized_write",
        "unknown_team",
        "whitelisted_write",
        "both_violation",
    } <= scenarios
    assert len(rows) == config.request_count
    assert any(row["expected_result"] == "load_error" for row in rows)
    assert any(
        row["expected_violation_types"] == "subscription|write"
        for row in rows
    )


def test_generator_config_exposes_seed_scale_and_ratios(config) -> None:
    assert config.seed == 20261208
    assert config.team_count == 3
    assert config.team_size == 3
    assert sum(config.violation_ratios.values()) == 1.0
