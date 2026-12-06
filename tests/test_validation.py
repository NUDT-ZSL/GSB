from __future__ import annotations

from app.errors import (
    DEVICE_TIME_SLICE_CAPACITY_INVALID,
    REPLICA_FIELD_MISSING,
    REPLICA_WEIGHT_NON_POSITIVE,
    ValidationError,
)
from app.validation import require_valid, validate_devices, validate_replicas


def test_missing_replica_field_has_integer_code_and_replica_id():
    replicas, errors = validate_replicas(
        [
            {
                "replica_id": "scan-a-1",
                "scanner_group": "scanner-a",
                "memory_required_mb": 2048,
                "retention_weight": 3.0,
            }
        ]
    )
    assert not replicas
    assert errors[0].code == REPLICA_FIELD_MISSING
    assert errors[0].replica_id == "scan-a-1"
    assert errors[0].details["field"] == "estimated_slices"


def test_non_positive_weight_is_rejected_with_replica_id():
    replicas, errors = validate_replicas(
        [
            {
                "replica_id": "scan-b-1",
                "scanner_group": "scanner-b",
                "memory_required_mb": 2048,
                "estimated_slices": 2,
                "retention_weight": 0,
            }
        ]
    )
    assert not replicas
    assert errors[0].code == REPLICA_WEIGHT_NON_POSITIVE
    assert errors[0].replica_id == "scan-b-1"


def test_invalid_device_capacity_has_integer_business_code():
    devices, errors = validate_devices(
        [
            {
                "device_id": "gpu-1",
                "time_slice_capacity": 0,
                "memory_capacity_mb": 12000,
            }
        ]
    )
    assert not devices
    assert errors[0].code == DEVICE_TIME_SLICE_CAPACITY_INVALID
    assert errors[0].device_id == "gpu-1"


def test_require_valid_raises_all_collected_business_errors(tmp_path):
    import json

    (tmp_path / "replicas.json").write_text(
        json.dumps(
            {
                "replicas": [
                    {
                        "replica_id": "bad",
                        "scanner_group": "scanner-a",
                        "memory_required_mb": 1000,
                        "estimated_slices": 1,
                        "retention_weight": -1,
                    },
                    {
                        "replica_id": "missing",
                        "scanner_group": "scanner-b",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "devices.json").write_text(
        json.dumps(
            {
                "devices": [
                    {
                        "device_id": "gpu",
                        "time_slice_capacity": 10,
                        "memory_capacity_mb": 12000,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    try:
        require_valid(tmp_path / "replicas.json", tmp_path / "devices.json")
    except ValidationError as error:
        assert error.primary_code >= 1000
        assert error.errors[0].replica_id == "bad"
    else:
        raise AssertionError("invalid declarations were accepted")

