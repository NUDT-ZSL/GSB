from __future__ import annotations

import json

from ecological_lm.config import CATEGORY_FILES
from ecological_lm.data_gen import generate_bundle
from ecological_lm.data_validation import validate_bundle
from ecological_lm.deterministic import configure_determinism, tensor_state_hash
from ecological_lm.model import create_initial_snapshot


def test_generation_is_reproducible(tmp_path):
    configure_determinism(12345)
    first = generate_bundle(tmp_path / "first", seed=12345, records_per_type=3, validation_per_type=2)
    second = generate_bundle(tmp_path / "second", seed=12345, records_per_type=3, validation_per_type=2)
    assert first["vocab_size"] == second["vocab_size"]
    for category, filename in CATEGORY_FILES.items():
        assert (tmp_path / "first" / "corpus" / filename).read_bytes() == (
            tmp_path / "second" / "corpus" / filename
        ).read_bytes()
    first_config = json.loads((tmp_path / "first" / "configs" / "model_config.json").read_text())
    first_snapshot = create_initial_snapshot(first_config, tmp_path / "first" / "snapshots", 12345)
    second_snapshot = create_initial_snapshot(
        first_config,
        tmp_path / "second" / "snapshots",
        12345,
    )
    assert tensor_state_hash(first_snapshot["state_dict"]) == tensor_state_hash(
        second_snapshot["state_dict"]
    )
    assert first_snapshot["state_hash"] == second_snapshot["state_hash"]


def test_validation_errors_include_file_and_line(experiment, tmp_path):
    data_dir = tmp_path / "invalid-data"
    generate_bundle(data_dir, seed=7, records_per_type=2, validation_per_type=1)
    path = data_dir / "corpus" / CATEGORY_FILES["vegetation_composition"]
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"record_type":"vegetation_composition","sample_id":"bad-1","plot_id":"X-1"}\n')
    report = validate_bundle(data_dir, tmp_path / "invalid-artifacts")
    assert report["status"] == "error"
    assert report["error_count"] >= 3
    for error in report["errors"]:
        assert error["file"]
        assert error["line"] > 0
    assert any(error["code"] == "missing_field" for error in report["errors"])
    assert any(error["code"] == "invalid_plot_id" for error in report["errors"])


def test_token_summary_has_three_categories(experiment):
    report = validate_bundle(experiment["data_dir"], experiment["artifact_dir"])
    assert report["error_count"] == 0
    types = report["corpus"]["by_type"]
    assert set(types) == {"vegetation_composition", "restoration_record", "survey_report"}
    assert all(types[category]["token_count"] > 0 for category in types)
    assert all(types[category]["records"] == 12 for category in types)
