from __future__ import annotations

import numpy as np
import pytest

from irrigation.config import build_default_config
from irrigation.generator import generate_dataset
from irrigation.preprocessing import (
    FILL_FALLBACK,
    FILL_LINEAR,
    FILL_NEIGHBOR,
    FILL_ZERO,
    preprocess_dataset,
)


@pytest.fixture(scope="module")
def default_preprocessed():
    dataset = generate_dataset(build_default_config(seed=11, days=120))
    return dataset, preprocess_dataset(dataset)


def test_missing_soil_is_linearly_interpolated_within_bounds(
    default_preprocessed,
):
    dataset, preprocessed = default_preprocessed
    zone_payload = dataset["zones"][2]
    zone_pp = preprocessed["zones"][2]
    saturation = dataset["config"]["zones"][2]["soil"]["saturation"]
    interval = next(
        item
        for item in zone_payload["anomaly_intervals"]
        if item["type"] == "missing"
    )
    lo, hi = interval["start_index"], interval["end_index"]
    values = np.asarray(
        zone_pp["imputed_physical"]["soil_moisture"], dtype=float
    )[lo : hi + 1]
    assert np.all(values >= 0.0)
    assert np.all(values <= saturation)
    assert all(
        source == FILL_LINEAR
        for source in zone_pp["fill_sources"]["soil_moisture"][lo : hi + 1]
    )
    raw = np.asarray(
        [
            np.nan if value is None else value
            for value in zone_payload["observations"]["soil_moisture"]
        ],
        dtype=float,
    )
    valid = np.flatnonzero(np.isfinite(raw))
    expected = np.interp(np.arange(lo, hi + 1), valid, raw[valid])
    np.testing.assert_allclose(values, expected, atol=1e-6)


def test_rain_missing_is_zero_and_temperature_uses_neighbour_mean(
    default_preprocessed,
):
    dataset, preprocessed = default_preprocessed
    zone_payload = dataset["zones"][2]
    zone_pp = preprocessed["zones"][2]
    interval = next(
        item
        for item in zone_payload["anomaly_intervals"]
        if item["type"] == "missing"
    )
    lo, hi = interval["start_index"], interval["end_index"]
    assert np.all(
        np.asarray(zone_pp["imputed_physical"]["precipitation"])[lo : hi + 1]
        == 0.0
    )
    assert all(
        source == FILL_ZERO
        for source in zone_pp["fill_sources"]["precipitation"][lo : hi + 1]
    )
    assert all(
        source == FILL_NEIGHBOR
        for source in zone_pp["fill_sources"]["temperature"][lo : hi + 1]
    )
    assert all(
        source == FILL_NEIGHBOR
        for source in zone_pp["fill_sources"]["evaporation"][lo : hi + 1]
    )


def test_out_of_range_readings_are_rejected_and_counted():
    config = build_default_config(seed=19, days=40)
    config["anomalies"].append(
        {
            "type": "out_of_range",
            "zone_id": "Z4",
            "start_date": "2024-04-11",
            "end_date": "2024-04-11",
            "variable": "soil_moisture",
            "value": 1.25,
            "description": "calibration spike above saturation",
        }
    )
    dataset = generate_dataset(config)
    preprocessed = preprocess_dataset(dataset)
    zone = preprocessed["zones"][3]
    assert zone["out_of_range_counts"]["soil_moisture"] >= 1
    assert zone["effective_sample_counts"]["soil_moisture"] < 40
    assert zone["range_rejected_mask"]["soil_moisture"][10] is True
    assert 0.0 <= zone["imputed_physical"]["soil_moisture"][10] <= 0.45


def test_all_missing_series_uses_bounded_fallback():
    config = build_default_config(seed=23, days=20)
    dataset = generate_dataset(config)
    for payload in dataset["zones"]:
        payload["observations"]["soil_moisture"] = [None] * 20
        payload["missing_mask"]["soil_moisture"] = [True] * 20
    preprocessed = preprocess_dataset(dataset)
    for zone_pp, zone_cfg in zip(preprocessed["zones"], config["zones"]):
        saturation = zone_cfg["soil"]["saturation"]
        values = np.asarray(
            zone_pp["imputed_physical"]["soil_moisture"], dtype=float
        )
        assert np.all(values >= 0.0)
        assert np.all(values <= saturation)
        assert all(
            source == FILL_FALLBACK
            for source in zone_pp["fill_sources"]["soil_moisture"]
        )
        assert zone_pp["effective_sample_counts"]["soil_moisture"] == 0
