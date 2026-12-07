from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from .constants import (
    CALIBRATION_V1_EFFECTIVE,
    CALIBRATION_V2_EFFECTIVE,
    CALIBRATION_V21_EFFECTIVE,
    DEFAULT_SEED,
    DUPLICATE_KEYS,
    HOLDOUT_WORKPIECES,
    LATE_LABEL_KEYS,
    LEGACY_DUAL_VERSION_KEY,
    LEGACY_POOL_BUILT_AT,
    MEASUREMENT_WINDOW_START,
    N_WORKPIECES,
    STAGE_CODES,
    STAGES,
    SUPERSEDED_KEYS,
    UPGRADE_SCOPE_WORKPIECES,
    VOIDED_KEYS,
    WORKPIECE_IDS,
)
from .features import (
    FEATURE_NAMES,
    base_feature_specs,
    compute_features,
    upgraded_feature_specs,
)
from .util import isoformat, parse_datetime, read_json, sha256_file, sha256_json, write_json
from .versions import CalibrationRegistry


def calibration_versions(include_update: bool = False) -> list[dict[str, Any]]:
    v1_specs = base_feature_specs()
    v2_specs = upgraded_feature_specs(high_order_weight=0.45)
    versions = [
        {
            "version_id": "CAL-1.0",
            "effective_at": CALIBRATION_V1_EFFECTIVE,
            "order": 1,
            "scope": {"mode": "all", "workpiece_ids": []},
            "feature_specs": v1_specs,
            "note": "Phase mean and robust fringe contrast; local slope is first-difference RMS.",
        },
        {
            "version_id": "CAL-2.0",
            "effective_at": CALIBRATION_V2_EFFECTIVE,
            "order": 2,
            "scope": {
                "mode": "selected_workpieces",
                "workpiece_ids": list(UPGRADE_SCOPE_WORKPIECES),
            },
            "feature_specs": v2_specs,
            "note": "Selected workpieces add a second-difference term to local slope RMS.",
        },
    ]
    if include_update:
        v21_specs = upgraded_feature_specs(high_order_weight=0.70)
        versions.append(
            {
                "version_id": "CAL-2.1",
                "effective_at": CALIBRATION_V21_EFFECTIVE,
                "order": 3,
                "scope": {
                    "mode": "selected_workpieces",
                    "workpiece_ids": ["WP-04", "WP-12", "WP-20", "WP-24"],
                },
                "feature_specs": v21_specs,
                "note": "Post-build revision used only to demonstrate stale-conclusion detection.",
            }
        )
    return versions


def _phase_sequence(
    rng: np.random.Generator,
    *,
    base_mean: float,
    amplitude: float,
    density: float,
    phase_offset: float,
    ripple_amplitude: float,
    ripple_frequency: float,
    ripple_phase: float,
    micro_roughness: float,
    noise: float,
) -> list[float]:
    sample_count = 96
    x = np.linspace(0.0, 2.0 * np.pi, sample_count)
    phase = (
        base_mean
        + amplitude * np.sin(density * x + phase_offset)
        + ripple_amplitude * np.sin(ripple_frequency * x + ripple_phase)
        + micro_roughness * ((-1.0) ** np.arange(sample_count))
        + rng.normal(0.0, noise, sample_count)
    )
    return [float(round(value, 10)) for value in phase]


def _signature(phase_sequence: list[float], fringe_density: float) -> str:
    return sha256_json(
        {
            "phase_sequence": [round(float(value), 10) for value in phase_sequence],
            "fringe_density": round(float(fringe_density), 10),
        }
    )


def _error_label(rng: np.random.Generator, micro_roughness: float, noise_scale: float = 0.35) -> int:
    score = 1.8 * (micro_roughness - 0.030) / 0.016 + rng.normal(0.0, noise_scale)
    return int(score > 0.0)


def _add_record(
    records: list[dict[str, Any]],
    *,
    workpiece_id: str,
    process_stage: str,
    measurement_id: str,
    measured_at: datetime,
    phase_sequence: list[float],
    fringe_density: float,
    status: str,
    record_purpose: str,
    label: int,
    label_measured_at: datetime,
    void_reason: str = "",
    voided_at: str = "",
    notes: str = "",
) -> None:
    records.append(
        {
            "measurement_id": measurement_id,
            "workpiece_id": workpiece_id,
            "process_stage": process_stage,
            "measured_at": isoformat(measured_at),
            "phase_sequence": phase_sequence,
            "fringe_density": round(float(fringe_density), 10),
            "phase_signature": _signature(phase_sequence, fringe_density),
            "status": status,
            "void_reason": void_reason,
            "voided_at": voided_at,
            "record_purpose": record_purpose,
            "label": int(label),
            "label_measured_at": isoformat(label_measured_at),
            "notes": notes,
        }
    )


def generate_records(seed: int = DEFAULT_SEED) -> list[dict[str, Any]]:
    rng = np.random.Generator(np.random.PCG64(seed))
    start = parse_datetime(MEASUREMENT_WINDOW_START)
    primary_records: dict[tuple[str, str], dict[str, Any]] = {}
    records: list[dict[str, Any]] = []

    for workpiece_index, workpiece_id in enumerate(WORKPIECE_IDS):
        base_mean = 0.72 + rng.uniform(-0.05, 0.05)
        amplitude0 = 0.34 + rng.uniform(-0.07, 0.07)
        ripple0 = rng.uniform(0.012, 0.040)
        ripple_frequency = rng.uniform(19.0, 29.0)
        ripple_phase = rng.uniform(0.0, 2.0 * np.pi)
        micro_roughness0 = rng.uniform(0.004, 0.022) * 2.0
        phase_offset = rng.uniform(0.0, 2.0 * np.pi)
        density0 = rng.uniform(10.0, 16.0)
        noise0 = rng.uniform(0.006, 0.018)

        workpiece_start = start + timedelta(hours=workpiece_index * 12)
        for stage_index, process_stage in enumerate(STAGES):
            density = density0 + stage_index * 2.0 + rng.uniform(-0.6, 0.6)
            amplitude = amplitude0 * (1.0 + stage_index * 0.04)
            ripple_amplitude = ripple0 * (1.0 + stage_index * 0.18)
            micro_roughness = micro_roughness0 * (1.0 + stage_index * 0.22)
            noise = noise0 * (1.0 + stage_index * 0.15)
            phase_sequence = _phase_sequence(
                rng,
                base_mean=base_mean,
                amplitude=amplitude,
                density=density,
                phase_offset=phase_offset,
                ripple_amplitude=ripple_amplitude,
                ripple_frequency=ripple_frequency,
                ripple_phase=ripple_phase,
                micro_roughness=micro_roughness,
                noise=noise,
            )
            measured_at = workpiece_start + timedelta(hours=stage_index * 6)
            label = _error_label(rng, micro_roughness)
            key = (workpiece_id, process_stage)
            late_label = key in LATE_LABEL_KEYS
            label_at = measured_at + timedelta(hours=72 if late_label else 0)
            measurement_id = f"{workpiece_id}-{STAGE_CODES[process_stage]}-P"
            _add_record(
                records,
                workpiece_id=workpiece_id,
                process_stage=process_stage,
                measurement_id=measurement_id,
                measured_at=measured_at,
                phase_sequence=phase_sequence,
                fringe_density=density,
                status="valid",
                record_purpose="primary",
                label=label,
                label_measured_at=label_at,
                notes="constructed label-after-snapshot anomaly" if late_label else "",
            )
            primary_records[key] = records[-1]

    for key in SUPERSEDED_KEYS:
        primary = primary_records[key]
        workpiece_id, process_stage = key
        stage_index = STAGES.index(process_stage)
        measured_at = parse_datetime(primary["measured_at"]) - timedelta(hours=4)
        phase_sequence = [round(value * 0.996, 10) for value in primary["phase_sequence"][::-1]]
        _add_record(
            records,
            workpiece_id=workpiece_id,
            process_stage=process_stage,
            measurement_id=f"{workpiece_id}-{STAGE_CODES[process_stage]}-S01",
            measured_at=measured_at,
            phase_sequence=phase_sequence,
            fringe_density=float(primary["fringe_density"]) + 0.35,
            status="valid",
            record_purpose="superseded_candidate",
            label=int(primary["label"]),
            label_measured_at=measured_at,
            notes="older re-measurement superseded by the later primary measurement",
        )

    for key in DUPLICATE_KEYS:
        primary = primary_records[key]
        workpiece_id, process_stage = key
        measured_at = parse_datetime(primary["measured_at"]) + timedelta(minutes=35)
        _add_record(
            records,
            workpiece_id=workpiece_id,
            process_stage=process_stage,
            measurement_id=f"{workpiece_id}-{STAGE_CODES[process_stage]}-D01",
            measured_at=measured_at,
            phase_sequence=list(primary["phase_sequence"]),
            fringe_density=float(primary["fringe_density"]),
            status="valid",
            record_purpose="exact_duplicate",
            label=int(primary["label"]),
            label_measured_at=measured_at,
            notes="same phase sequence and fringe density as the first valid record",
        )

    for key in VOIDED_KEYS:
        primary = primary_records[key]
        workpiece_id, process_stage = key
        measured_at = parse_datetime(primary["measured_at"]) + timedelta(minutes=20)
        phase_sequence = [round(value * 0.999 + (index % 3) * 1e-4, 10) for index, value in enumerate(primary["phase_sequence"])]
        _add_record(
            records,
            workpiece_id=workpiece_id,
            process_stage=process_stage,
            measurement_id=f"{workpiece_id}-{STAGE_CODES[process_stage]}-V01",
            measured_at=measured_at,
            phase_sequence=phase_sequence,
            fringe_density=float(primary["fringe_density"]) + 0.08,
            status="voided",
            record_purpose="voided_measurement",
            label=int(primary["label"]),
            label_measured_at=measured_at,
            voided_at=isoformat(measured_at + timedelta(minutes=35)),
            void_reason="operator_rejected_after_fringe_quality_check",
            notes="voided record is retained for audit and lineage only",
        )

    records.sort(key=lambda item: (item["measured_at"], item["measurement_id"]))
    for sequence_no, record in enumerate(records, start=1):
        record["sequence_no"] = sequence_no
    return records


def build_legacy_pool(
    records: list[dict[str, Any]],
    registry: CalibrationRegistry,
) -> dict[str, Any]:
    primary_by_key = {
        (record["workpiece_id"], record["process_stage"]): record
        for record in records
        if record["record_purpose"] == "primary"
    }
    samples: list[dict[str, Any]] = []
    bindings: list[dict[str, Any]] = []

    def add_sample(
        sample_id: str,
        record: dict[str, Any],
        version_id: str,
        revision: int,
        pool_note: str,
        active: bool = True,
    ) -> None:
        version = registry.get(version_id)
        features = compute_features(
            record["phase_sequence"],
            float(record["fringe_density"]),
            version.feature_specs,
        )
        samples.append(
            {
                "sample_id": sample_id,
                "workpiece_id": record["workpiece_id"],
                "process_stage": record["process_stage"],
                "measurement_id": record["measurement_id"],
                "phase_signature": record["phase_signature"],
                "snapshot_at": record["measured_at"],
                "label_value": record["label"],
                "label_measured_at": record["label_measured_at"],
                "calibration_version": version_id,
                "revision": revision,
                "active": active,
                "measurement_status": record["status"],
                "voided_at": record.get("voided_at", ""),
                "void_reason": record.get("void_reason", ""),
                "pool_note": pool_note,
            }
        )
        for feature_name in FEATURE_NAMES:
            spec = version.feature_specs[feature_name]
            bindings.append(
                {
                    "binding_id": f"{sample_id}-{feature_name}-r{revision}",
                    "sample_id": sample_id,
                    "feature_name": feature_name,
                    "value": features[feature_name],
                    "calibration_version": version_id,
                    "method": spec["method"],
                    "params": spec["params"],
                    "snapshot_at": record["measured_at"],
                    "revision": revision,
                    "active": active,
                }
            )

    first_voided_key = VOIDED_KEYS[0]
    voided_record = next(
        record
        for record in records
        if (record["workpiece_id"], record["process_stage"]) == first_voided_key
        and record["status"] == "voided"
    )
    add_sample(
        "LEGACY-VOIDED-001",
        voided_record,
        "CAL-1.0",
        1,
        "voided measurement incorrectly left active in the mixed historical pool",
    )

    dual_record = primary_by_key[LEGACY_DUAL_VERSION_KEY]
    add_sample(
        "LEGACY-DUAL-001-V1",
        dual_record,
        "CAL-1.0",
        1,
        "old calibration feature set still active beside upgraded features",
    )
    add_sample(
        "LEGACY-DUAL-001-V2",
        dual_record,
        "CAL-2.0",
        2,
        "upgraded calibration feature set active beside the old feature set",
    )

    first_duplicate_key = DUPLICATE_KEYS[0]
    duplicate_record = next(
        record
        for record in records
        if (record["workpiece_id"], record["process_stage"]) == first_duplicate_key
        and record["record_purpose"] == "exact_duplicate"
    )
    add_sample(
        "LEGACY-DUP-001",
        duplicate_record,
        "CAL-1.0",
        1,
        "exact duplicate retained in the mixed historical pool",
    )

    return {
        "schema_version": "1.0",
        "batch_id": "LEGACY-MIXED-001",
        "built_at": LEGACY_POOL_BUILT_AT,
        "description": "Intentionally inconsistent mixed pool used to validate the audit path.",
        "samples": samples,
        "feature_bindings": bindings,
    }


def generator_manifest(
    seed: int,
    records: list[dict[str, Any]],
    versions: list[dict[str, Any]],
    legacy_pool: dict[str, Any],
) -> dict[str, Any]:
    selected_count = N_WORKPIECES * len(STAGES)
    duplicate_measurement_ids = [
        record["measurement_id"]
        for record in records
        if record["record_purpose"] == "exact_duplicate"
    ]
    superseded_measurement_ids = [
        record["measurement_id"]
        for record in records
        if record["record_purpose"] == "superseded_candidate"
    ]
    voided_measurement_ids = [
        record["measurement_id"] for record in records if record["status"] == "voided"
    ]
    late_label_ids = [
        f"{workpiece_id}-{STAGE_CODES[stage]}-P"
        for workpiece_id, stage in LATE_LABEL_KEYS
    ]
    return {
        "schema_version": "1.0",
        "seed": seed,
        "workpiece_ids": list(WORKPIECE_IDS),
        "process_stages": list(STAGES),
        "holdout_workpieces": list(HOLDOUT_WORKPIECES),
        "upgrade_scope_workpieces": list(UPGRADE_SCOPE_WORKPIECES),
        "expected": {
            "measurement_record_count": len(records),
            "normalized_sample_count": selected_count,
            "base_feature_binding_count": selected_count * len(FEATURE_NAMES),
            "exact_duplicate_count": len(duplicate_measurement_ids),
            "superseded_count": len(superseded_measurement_ids),
            "voided_count": len(voided_measurement_ids),
            "affected_sample_count": len(UPGRADE_SCOPE_WORKPIECES) * len(STAGES),
            "affected_feature_column_count": len(UPGRADE_SCOPE_WORKPIECES) * len(STAGES),
            "reused_feature_binding_count": selected_count * len(FEATURE_NAMES)
            - len(UPGRADE_SCOPE_WORKPIECES) * len(STAGES),
            "holdout_sample_count": len(HOLDOUT_WORKPIECES) * len(STAGES),
        },
        "embedded_cases": {
            "duplicate_keys": [list(key) for key in DUPLICATE_KEYS],
            "duplicate_measurement_ids": duplicate_measurement_ids,
            "superseded_keys": [list(key) for key in SUPERSEDED_KEYS],
            "superseded_measurement_ids": superseded_measurement_ids,
            "voided_keys": [list(key) for key in VOIDED_KEYS],
            "voided_measurement_ids": voided_measurement_ids,
            "late_label_sample_ids": late_label_ids,
            "legacy_dual_version_key": list(LEGACY_DUAL_VERSION_KEY),
            "legacy_voided_sample_ids": ["LEGACY-VOIDED-001"],
            "legacy_duplicate_sample_ids": ["LEGACY-DUP-001"],
        },
        "calibration_version_set_hash": sha256_json(versions),
        "legacy_pool_hash": sha256_json(legacy_pool),
    }


def generate_all(out_dir: str | Path, seed: int = DEFAULT_SEED, include_update: bool = True) -> dict[str, Any]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    versions = calibration_versions(include_update=False)
    updated_versions = calibration_versions(include_update=True)
    records = generate_records(seed)
    registry = CalibrationRegistry(versions)
    legacy_pool = build_legacy_pool(records, registry)
    manifest = generator_manifest(seed, records, versions, legacy_pool)

    measurements_payload = {
        "schema_version": "1.0",
        "seed": seed,
        "generated_at": "2026-01-04T00:00:00+08:00",
        "records": records,
    }
    versions_payload = {
        "schema_version": "1.0",
        "generated_at": "2026-01-04T00:00:00+08:00",
        "versions": versions,
    }
    updated_payload = {
        "schema_version": "1.0",
        "generated_at": "2026-04-05T00:00:00+08:00",
        "versions": updated_versions,
    }
    write_json(out_dir / "measurements.json", measurements_payload)
    write_json(out_dir / "calibration_versions.json", versions_payload)
    if include_update:
        write_json(out_dir / "calibration_versions_updated.json", updated_payload)
    write_json(out_dir / "legacy_pool.json", legacy_pool)
    write_json(out_dir / "generator_manifest.json", manifest)

    files = [
        "measurements.json",
        "calibration_versions.json",
        "legacy_pool.json",
        "generator_manifest.json",
    ]
    if include_update:
        files.append("calibration_versions_updated.json")
    manifest["artifact_hashes"] = {name: sha256_file(out_dir / name) for name in files}
    write_json(out_dir / "generator_manifest.json", manifest)
    return manifest


def load_measurements(path: str | Path) -> list[dict[str, Any]]:
    payload = read_json(path)
    return payload["records"] if isinstance(payload, dict) else payload

