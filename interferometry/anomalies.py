from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable, Mapping

from .util import sha256_json


RECOMMENDATIONS = {
    "LABEL_AFTER_SNAPSHOT": (
        "Quarantine the sample from training/evaluation until the label is re-measured at or "
        "before the feature snapshot, or rebuild the snapshot at the label timestamp."
    ),
    "VOIDED_MEASUREMENT_IN_POOL": (
        "Remove the sample from the active pool and retain it only as lineage evidence; retrain "
        "the affected batch after purging voided measurements."
    ),
    "DUAL_ACTIVE_CALIBRATION_FEATURES": (
        "Choose one active calibration feature set for the workpiece/process key, mark the other "
        "revision superseded, and rewrite the pool so only one active revision remains."
    ),
    "MULTIPLE_ACTIVE_SAMPLES_SAME_KEY": (
        "Apply the duplicate adjudication policy to the mixed pool and leave exactly one active "
        "measurement for each workpiece/process key."
    ),
    "DUPLICATE_MEASUREMENT_IN_POOL": (
        "Apply the exact-signature duplicate policy to the mixed pool, retain the first valid "
        "measurement, and remove the later duplicate binding from the active pool."
    ),
}


def _anomaly(
    *,
    anomaly_type: str,
    source: str,
    workpiece_id: str,
    process_stage: str,
    sample_ids: list[str],
    measurement_ids: list[str],
    calibration_versions: list[str],
    details: Mapping[str, Any],
    severity: str = "high",
) -> dict[str, Any]:
    identity = {
        "type": anomaly_type,
        "source": source,
        "workpiece_id": workpiece_id,
        "process_stage": process_stage,
        "sample_ids": sorted(sample_ids),
    }
    return {
        "anomaly_id": f"AN-{sha256_json(identity)[:10].upper()}",
        "anomaly_type": anomaly_type,
        "source": source,
        "workpiece_id": workpiece_id,
        "process_stage": process_stage,
        "sample_ids": "|".join(sorted(sample_ids)),
        "measurement_ids": "|".join(sorted(measurement_ids)),
        "calibration_versions": "|".join(sorted(set(calibration_versions))),
        "severity": severity,
        "details": dict(details),
        "recommendation": RECOMMENDATIONS.get(anomaly_type, "Review the affected lineage manually."),
    }


def audit_consistency(
    *,
    samples: Iterable[Mapping[str, Any]],
    active_bindings: Iterable[Mapping[str, Any]],
    legacy_pool: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    samples = list(samples)
    anomalies: list[dict[str, Any]] = []

    active_versions_by_sample: dict[str, set[str]] = defaultdict(set)
    binding_versions_by_sample_feature: dict[tuple[str, str], set[str]] = defaultdict(set)
    for binding in active_bindings:
        if not bool(binding.get("active", True)):
            continue
        sample_id = str(binding["sample_id"])
        active_versions_by_sample[sample_id].add(str(binding["calibration_version"]))
        binding_versions_by_sample_feature[(sample_id, str(binding["feature_name"]))].add(
            str(binding["calibration_version"])
        )

    for sample in samples:
        sample_id = str(sample["sample_id"])
        snapshot_at = str(sample["measurement_at"])
        label_at = str(sample["label_measured_at"])
        if _lag_seconds(snapshot_at, label_at) > 0:
            anomalies.append(
                _anomaly(
                    anomaly_type="LABEL_AFTER_SNAPSHOT",
                    source="current_pool",
                    workpiece_id=str(sample["workpiece_id"]),
                    process_stage=str(sample["process_stage"]),
                    sample_ids=[sample_id],
                    measurement_ids=[str(sample["measurement_id"])],
                    calibration_versions=sorted(active_versions_by_sample[sample_id]),
                    details={
                        "snapshot_at": snapshot_at,
                        "label_measured_at": label_at,
                        "lag_seconds": _lag_seconds(snapshot_at, label_at),
                    },
                )
            )
        if str(sample["measurement_status"]) != "valid":
            anomalies.append(
                _anomaly(
                    anomaly_type="VOIDED_MEASUREMENT_IN_POOL",
                    source="current_pool",
                    workpiece_id=str(sample["workpiece_id"]),
                    process_stage=str(sample["process_stage"]),
                    sample_ids=[sample_id],
                    measurement_ids=[str(sample["measurement_id"])],
                    calibration_versions=sorted(active_versions_by_sample[sample_id]),
                    details={"measurement_status": sample["measurement_status"]},
                )
            )
        duplicated_feature_versions = {
            feature: sorted(versions)
            for (candidate_sample_id, feature), versions in binding_versions_by_sample_feature.items()
            if candidate_sample_id == sample_id and len(versions) > 1
        }
        if duplicated_feature_versions:
            anomalies.append(
                _anomaly(
                    anomaly_type="DUAL_ACTIVE_CALIBRATION_FEATURES",
                    source="current_pool",
                    workpiece_id=str(sample["workpiece_id"]),
                    process_stage=str(sample["process_stage"]),
                    sample_ids=[sample_id],
                    measurement_ids=[str(sample["measurement_id"])],
                    calibration_versions=sorted(active_versions_by_sample[sample_id]),
                    details={"feature_version_conflicts": duplicated_feature_versions},
                )
            )

    legacy_key_groups: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    combined_active_entries: list[dict[str, Any]] = []
    for sample in samples:
        combined_active_entries.append(
            {
                "sample_id": str(sample["sample_id"]),
                "workpiece_id": str(sample["workpiece_id"]),
                "process_stage": str(sample["process_stage"]),
                "measurement_id": str(sample["measurement_id"]),
                "phase_signature": str(sample.get("phase_signature", "")),
                "calibration_versions": sorted(active_versions_by_sample[str(sample["sample_id"])]),
                "source": "current_pool",
            }
        )
    if legacy_pool:
        for legacy_sample in legacy_pool.get("samples", []):
            if not bool(legacy_sample.get("active", True)):
                continue
            key = (str(legacy_sample["workpiece_id"]), str(legacy_sample["process_stage"]))
            legacy_key_groups[key].append(legacy_sample)
            combined_active_entries.append(
                {
                    "sample_id": str(legacy_sample["sample_id"]),
                    "workpiece_id": key[0],
                    "process_stage": key[1],
                    "measurement_id": str(legacy_sample["measurement_id"]),
                    "phase_signature": str(legacy_sample.get("phase_signature", "")),
                    "calibration_versions": [str(legacy_sample["calibration_version"])],
                    "source": "legacy_pool",
                }
            )
            snapshot_at = str(legacy_sample["snapshot_at"])
            label_at = str(legacy_sample["label_measured_at"])
            if _lag_seconds(snapshot_at, label_at) > 0:
                anomalies.append(
                    _anomaly(
                        anomaly_type="LABEL_AFTER_SNAPSHOT",
                        source="legacy_pool",
                        workpiece_id=key[0],
                        process_stage=key[1],
                        sample_ids=[str(legacy_sample["sample_id"])],
                        measurement_ids=[str(legacy_sample["measurement_id"])],
                        calibration_versions=[str(legacy_sample["calibration_version"])],
                        details={
                            "pool_batch_id": legacy_pool.get("batch_id", ""),
                            "snapshot_at": snapshot_at,
                            "label_measured_at": label_at,
                            "lag_seconds": _lag_seconds(snapshot_at, label_at),
                        },
                    )
                )
            if str(legacy_sample.get("measurement_status")) != "valid":
                anomalies.append(
                    _anomaly(
                        anomaly_type="VOIDED_MEASUREMENT_IN_POOL",
                        source="legacy_pool",
                        workpiece_id=key[0],
                        process_stage=key[1],
                        sample_ids=[str(legacy_sample["sample_id"])],
                        measurement_ids=[str(legacy_sample["measurement_id"])],
                        calibration_versions=[str(legacy_sample["calibration_version"])],
                        details={
                            "pool_batch_id": legacy_pool.get("batch_id", ""),
                            "measurement_status": legacy_sample.get("measurement_status"),
                            "voided_at": legacy_sample.get("voided_at", ""),
                            "void_reason": legacy_sample.get("void_reason", ""),
                            "pool_note": legacy_sample.get("pool_note", ""),
                        },
                    )
                )

    for key, legacy_samples in sorted(legacy_key_groups.items()):
        versions = sorted({str(sample["calibration_version"]) for sample in legacy_samples})
        if len(versions) > 1:
            anomalies.append(
                _anomaly(
                    anomaly_type="DUAL_ACTIVE_CALIBRATION_FEATURES",
                    source="legacy_pool",
                    workpiece_id=key[0],
                    process_stage=key[1],
                    sample_ids=[str(sample["sample_id"]) for sample in legacy_samples],
                    measurement_ids=[str(sample["measurement_id"]) for sample in legacy_samples],
                    calibration_versions=versions,
                    details={
                        "pool_batch_id": legacy_pool.get("batch_id", "") if legacy_pool else "",
                        "active_revisions": sorted(int(sample.get("revision", 1)) for sample in legacy_samples),
                        "pool_binding_revision_count": len(legacy_samples),
                    },
                )
            )
        elif len(legacy_samples) > 1:
            anomalies.append(
                _anomaly(
                    anomaly_type="MULTIPLE_ACTIVE_SAMPLES_SAME_KEY",
                    source="legacy_pool",
                    workpiece_id=key[0],
                    process_stage=key[1],
                    sample_ids=[str(sample["sample_id"]) for sample in legacy_samples],
                    measurement_ids=[str(sample["measurement_id"]) for sample in legacy_samples],
                    calibration_versions=versions,
                    details={
                        "pool_batch_id": legacy_pool.get("batch_id", "") if legacy_pool else "",
                        "active_sample_count": len(legacy_samples),
                    },
                )
            )

    signature_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for entry in combined_active_entries:
        signature_groups[
            (entry["workpiece_id"], entry["process_stage"], entry["phase_signature"])
        ].append(entry)
    for key, entries in sorted(signature_groups.items()):
        if not key[2] or len(entries) < 2:
            continue
        if len({entry["measurement_id"] for entry in entries}) < 2:
            continue
        anomalies.append(
            _anomaly(
                anomaly_type="DUPLICATE_MEASUREMENT_IN_POOL",
                source="combined_pool",
                workpiece_id=key[0],
                process_stage=key[1],
                sample_ids=[entry["sample_id"] for entry in entries],
                measurement_ids=[entry["measurement_id"] for entry in entries],
                calibration_versions=[
                    version
                    for entry in entries
                    for version in entry["calibration_versions"]
                ],
                details={
                    "phase_signature": key[2],
                    "active_entries": [
                        {
                            "sample_id": entry["sample_id"],
                            "measurement_id": entry["measurement_id"],
                            "source": entry["source"],
                        }
                        for entry in entries
                    ],
                },
            )
        )

    anomalies.sort(key=lambda row: (row["anomaly_type"], row["source"], row["workpiece_id"], row["process_stage"]))
    counts = Counter(row["anomaly_type"] for row in anomalies)
    return {
        "schema_version": "1.0",
        "anomaly_count": len(anomalies),
        "anomaly_type_counts": dict(sorted(counts.items())),
        "source_counts": dict(sorted(Counter(row["source"] for row in anomalies).items())),
        "anomalies": anomalies,
    }


def _lag_seconds(snapshot_at: str, label_at: str) -> int:
    from .util import parse_datetime

    return int((parse_datetime(label_at) - parse_datetime(snapshot_at)).total_seconds())

