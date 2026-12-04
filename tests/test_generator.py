from __future__ import annotations

import json

from irrigation.config import build_default_config
from irrigation.generator import dataset_to_json_bytes, generate_dataset


def test_generator_is_byte_identical_for_repeated_config():
    config = build_default_config(seed=12345, start_date="2024-03-15", days=90)
    first = dataset_to_json_bytes(generate_dataset(config))
    second = dataset_to_json_bytes(generate_dataset(config))
    assert first == second
    assert len(first) > 1000
    assert json.loads(first.decode("utf-8"))["seed"] == 12345


def test_generator_embeds_truth_masks_and_three_anomaly_types():
    config = build_default_config(seed=7, days=120)
    dataset = generate_dataset(config)
    assert dataset["days"] == 120
    assert len(dataset["dates"]) == 120
    assert [zone["zone_id"] for zone in dataset["zones"]] == [
        "Z1",
        "Z2",
        "Z3",
        "Z4",
    ]

    anomaly_types = set()
    for zone in dataset["zones"]:
        assert len(zone["truth"]["state_index"]) == 120
        assert len(zone["truth"]["root_zone_moisture"]) == 120
        for name in (
            "soil_moisture",
            "temperature",
            "precipitation",
            "evaporation",
        ):
            assert len(zone["observations"][name]) == 120
            assert len(zone["missing_mask"][name]) == 120
        anomaly_types.update(
            interval["type"] for interval in zone["anomaly_intervals"]
        )
    assert {"drought", "heavy_rain", "missing"}.issubset(anomaly_types)


def test_generator_heavy_rain_and_missing_are_materialised():
    dataset = generate_dataset(build_default_config(days=120))
    z1 = dataset["zones"][0]
    z2 = dataset["zones"][1]
    z3 = dataset["zones"][2]

    drought = next(
        interval
        for interval in z1["anomaly_intervals"]
        if interval["type"] == "drought"
    )
    lo, hi = drought["start_index"], drought["end_index"]
    assert all(
        state == 0 for state in z1["truth"]["state_index"][lo : hi + 1]
    )

    heavy = next(
        interval
        for interval in z2["anomaly_intervals"]
        if interval["type"] == "heavy_rain"
    )
    lo, hi = heavy["start_index"], heavy["end_index"]
    rain = [
        value or 0.0
        for value in z2["observations"]["precipitation"][lo : hi + 1]
    ]
    assert sum(rain) > 70.0
    assert max(z2["truth"]["state_index"][lo : hi + 1]) == 2

    missing = next(
        interval
        for interval in z3["anomaly_intervals"]
        if interval["type"] == "missing"
    )
    lo, hi = missing["start_index"], missing["end_index"]
    assert all(z3["missing_mask"]["soil_moisture"][lo : hi + 1])
    assert all(
        value is None
        for value in z3["observations"]["soil_moisture"][lo : hi + 1]
    )
