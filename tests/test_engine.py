from __future__ import annotations

import threading
from pathlib import Path

from imaging_federation.assets import load_task_assets
from imaging_federation.engine import AccountingEngine, normalize_settings


ROOT = Path(__file__).resolve().parents[1]


def test_engine_stops_between_rounds_when_cancelled() -> None:
    settings = normalize_settings({}, base_dir=ROOT)
    assets = load_task_assets(
        settings.model_spec_path,
        settings.manifest_path,
        settings.dataset_path,
        rounds=settings.rounds,
        seed=settings.seed,
    )
    cancel = threading.Event()
    calls = {"count": 0}

    def publish(_report, _progress) -> None:
        calls["count"] += 1
        if calls["count"] >= 10:
            cancel.set()

    report = AccountingEngine(assets, settings).run(
        should_cancel=cancel.is_set,
        progress_callback=publish,
    )
    assert report["completion_status"] == "cancelled"
    assert report["recommendation"]["status"] == "cancelled"
    assert len(report["baseline"]["rounds"]) == 6
    for configuration in report["configurations"]:
        assert len(configuration["rounds"]) <= len(assets.rounds)
        if not configuration["measurement_complete"]:
            assert configuration["cancelled_after_round"] is not None


def test_default_sweep_recommends_minimum_feasible_bytes() -> None:
    settings = normalize_settings({}, base_dir=ROOT)
    assets = load_task_assets(
        settings.model_spec_path,
        settings.manifest_path,
        settings.dataset_path,
        rounds=settings.rounds,
        seed=settings.seed,
    )
    report = AccountingEngine(assets, settings).run(should_cancel=lambda: False)
    assert report["completion_status"] == "completed"
    assert [round_data["round_index"] for round_data in report["baseline"]["rounds"]] == [
        1,
        2,
        3,
        4,
        5,
        6,
    ]
    feasible = [
        configuration
        for configuration in report["configurations"]
        if configuration["meets_tolerance"]
    ]
    minimum = min(
        configuration["communication_totals"]["transmitted_bytes"]
        for configuration in feasible
    )
    recommendation = report["recommendation"]
    assert recommendation["status"] == "recommended"
    assert recommendation["compressed_bytes"] == minimum
    assert recommendation["config_id"] == "b2_s0.50"
    assert recommendation["compressed_bytes"] == 367
    assert len(report["feasible_configurations"]) == len(feasible)
