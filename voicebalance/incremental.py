"""Dependency-scoped recomputation and sample-exact full comparison."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .config import Config, ConfigError, dump_json
from .detect import detect_all, detect_for_cell, detection_cells_for_change
from .gains import apply_gains, gain_map_from_rows, limits_from_rows, solve_all
from .measure import measure_bar, measure_all
from .pcm import sha256_array
from .pipeline import (
    _effect_summary,
    _gained_pcm_metadata,
    load_generated,
)
from .score import Score, resolve_score
from .snapshot import SnapshotStore, build_snapshot, diff_snapshots


@dataclass
class Adjustment:
    voice_id: int
    bars: list[int] | str
    target_db: float | None = None
    gain_delta_db: float = 0.0

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Adjustment":
        if not isinstance(raw, dict):
            raise ConfigError("adjustment must be an object")
        try:
            voice_id = int(raw["voice_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ConfigError("adjustment needs an integer voice_id") from exc
        bars = raw.get("bars", "all")
        if bars != "all":
            if not isinstance(bars, list) or not bars:
                raise ConfigError("adjustment.bars must be 'all' or a non-empty list")
            bars = [int(item) for item in bars]
        target_raw = raw.get("target_db")
        target_db = None if target_raw is None else float(target_raw)
        gain_delta = float(raw.get("gain_delta_db", 0.0))
        if target_db is None and gain_delta == 0.0:
            raise ConfigError("adjustment must change target_db or gain_delta_db")
        return cls(
            voice_id=voice_id,
            bars=bars,
            target_db=target_db,
            gain_delta_db=gain_delta,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "voice_id": self.voice_id,
            "bars": copy.deepcopy(self.bars),
            "target_db": self.target_db,
            "gain_delta_db": self.gain_delta_db,
        }

    def bar_indices(self, config: Config) -> list[int]:
        if self.bars == "all":
            return list(config.bar_indices)
        return sorted(int(item) for item in self.bars)


def _measurement_from_cell(cell: dict[str, Any]) -> dict[str, Any]:
    length = int(cell["end_sample"]) - int(cell["start_sample"])
    return {
        "bar_index": int(cell["bar_index"]),
        "voice_id": int(cell["voice_id"]),
        "role": cell.get("role", "inner"),
        "start_sample": int(cell["start_sample"]),
        "end_sample": int(cell["end_sample"]),
        "length_samples": length,
        "frame_count": int(cell.get("frame_count", 0)),
        "power": float(cell["input_power"]),
        "energy": float(cell["input_power"]) * length,
        "rms": float(cell["input_rms"]),
        "loudness_db": float(cell["input_loudness_db"]),
        "peak": float(cell["input_peak"]),
        "peak_dbfs": float(cell["input_peak_dbfs"]),
        "dynamic_range_db": float(cell["dynamic_range_db"]),
    }


def _measurement_map_from_cells(cells: list[dict[str, Any]]) -> dict[tuple[int, int], dict[str, Any]]:
    return {
        (int(cell["voice_id"]), int(cell["bar_index"])): _measurement_from_cell(cell)
        for cell in cells
    }


def _enrich_gain_row(row: dict[str, Any], measurement: dict[str, Any], score: Score, config: Config) -> dict[str, Any]:
    weak_events = score.weak_for(int(row["voice_id"]), int(row["bar_index"]))
    row["frame_count"] = int(measurement["frame_count"])
    row["measurement_loudness_db"] = float(measurement["loudness_db"])
    if "true_loudness_db" in measurement:
        row["true_loudness_db"] = float(measurement["true_loudness_db"])
    row["weak_overlap"] = bool(weak_events)
    row["weak_ids"] = [event.id for event in weak_events]
    row["dynamic_range_limit_db"] = config.bar_by_index(
        int(row["bar_index"])
    ).dynamic_range_limit_db
    return row


def _jump_sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        int(row["position"]),
        int(row["voice_id"]),
        str(row["kind"]),
        "" if row.get("weak_id") is None else str(row["weak_id"]),
    )


def _measure_cells(
    config: Config,
    stems_float: dict[int, np.ndarray],
    truth_rows: list[dict[str, Any]],
    cells: set[tuple[int, int]],
) -> dict[tuple[int, int], dict[str, Any]]:
    truth_map = {
        (int(row["voice_id"]), int(row["bar_index"])): row for row in truth_rows
    }
    result: dict[tuple[int, int], dict[str, Any]] = {}
    for voice_id, bar_index in sorted(cells, key=lambda key: (key[1], key[0])):
        bar = config.bar_by_index(bar_index)
        measured = measure_bar(
            config,
            stems_float[voice_id],
            bar.start_sample,
            bar.end_sample,
        )
        row = {
            "bar_index": bar.index,
            "voice_id": voice_id,
            "role": "melody" if voice_id == bar.melody_voice else "inner",
            "start_sample": bar.start_sample,
            "end_sample": bar.end_sample,
            **measured,
        }
        truth = truth_map.get((voice_id, bar_index))
        if truth is not None:
            from .measure import power_to_db

            row["true_power"] = float(truth["true_power"])
            row["true_loudness_db"] = float(truth["true_loudness_db"])
            row["power_error_db"] = power_to_db(row["power"]) - power_to_db(
                float(truth["true_power"])
            )
            row["loudness_error_db"] = row["loudness_db"] - float(
                truth["true_loudness_db"]
            )
        result[(voice_id, bar_index)] = row
    return result


def compare_pcm_samplewise(
    score: Score,
    local_gained: dict[str, Any],
    full_gained: dict[str, Any],
) -> dict[str, Any]:
    """Compare quantized PCM sample by sample and locate the first difference."""

    per_voice: dict[str, Any] = {}
    first_global: dict[str, Any] | None = None
    for voice_id in sorted(score.config.voice_ids):
        local = local_gained["gained_int16"][voice_id]
        full = full_gained["gained_int16"][voice_id]
        differences = np.flatnonzero(local != full)
        if differences.size == 0:
            per_voice[str(voice_id)] = {
                "identical": True,
                "samples": int(local.shape[0]),
                "sha256_local": sha256_array(local),
                "sha256_full": sha256_array(full),
                "first_divergence_sample": None,
            }
            continue
        sample_index = int(differences[0])
        bar = score.bar_for_sample(sample_index)
        divergence = {
            "voice_id": voice_id,
            "sample_index": sample_index,
            "bar_index": bar.index,
            "local_int16": int(local[sample_index]),
            "full_int16": int(full[sample_index]),
            "local_float": float(local[sample_index]) / 32767.0,
            "full_float": float(full[sample_index]) / 32767.0,
        }
        per_voice[str(voice_id)] = {
            "identical": False,
            "samples": int(local.shape[0]),
            "sha256_local": sha256_array(local),
            "sha256_full": sha256_array(full),
            "first_divergence": divergence,
        }
        if first_global is None or sample_index < first_global["sample_index"]:
            first_global = divergence

    local_mix = local_gained["mix_int16"]
    full_mix = full_gained["mix_int16"]
    mix_diffs = np.flatnonzero(local_mix != full_mix)
    mix_identical = mix_diffs.size == 0
    mix_rows = {
        "identical": bool(mix_identical),
        "samples": int(local_mix.shape[0]),
        "sha256_local": sha256_array(local_mix),
        "sha256_full": sha256_array(full_mix),
        "first_divergence_sample": None,
    }
    if not mix_identical:
        sample_index = int(mix_diffs[0])
        bar = score.bar_for_sample(sample_index)
        mix_div = {
            "stream": "mix",
            "sample_index": sample_index,
            "bar_index": bar.index,
            "voice_id": None,
            "local_int16": int(local_mix[sample_index]),
            "full_int16": int(full_mix[sample_index]),
        }
        mix_rows["first_divergence"] = mix_div
        if first_global is None or sample_index < first_global["sample_index"]:
            first_global = mix_div

    all_identical = all(row["identical"] for row in per_voice.values()) and mix_identical
    return {
        "all_identical": bool(all_identical),
        "no_divergence": bool(all_identical),
        "comparison": "quantized_int16_sample_by_sample",
        "voices": per_voice,
        "mix": mix_rows,
        "first_divergence": first_global,
        "conclusion": (
            "无分歧：局部重算与从零全量重算的增益后 PCM 逐采样一致。"
            if all_identical
            else "存在分歧：已定位首个不一致采样。"
        ),
    }


def _analysis_equivalence(
    local_rows: list[dict[str, Any]],
    full_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    local_map = gain_map_from_rows(local_rows)
    full_map = gain_map_from_rows(full_rows)
    gain_differences: list[dict[str, Any]] = []
    limit_differences: list[dict[str, Any]] = []
    for key in sorted(local_map):
        if key not in full_map:
            gain_differences.append(
                {"voice_id": key[0], "bar_index": key[1], "reason": "missing_full"}
            )
            continue
        local = local_map[key]
        full = full_map[key]
        if abs(float(local["applied_gain_db"]) - float(full["applied_gain_db"])) > 1e-9:
            gain_differences.append(
                {
                    "voice_id": key[0],
                    "bar_index": key[1],
                    "local_gain_db": float(local["applied_gain_db"]),
                    "full_gain_db": float(full["applied_gain_db"]),
                }
            )
        local_status =(
            bool(local["peak_limited"]),
            bool(local["dynamic_range_exceeded"]),
            bool(local["limited"]),
        )
        full_status = (
            bool(full["peak_limited"]),
            bool(full["dynamic_range_exceeded"]),
            bool(full["limited"]),
        )
        if local_status != full_status:
            limit_differences.append(
                {
                    "voice_id": key[0],
                    "bar_index": key[1],
                    "local_status": local_status,
                    "full_status": full_status,
                }
            )
    return {
        "identical": not gain_differences and not limit_differences,
        "gain_differences": gain_differences,
        "limit_status_differences": limit_differences,
    }


def _merge_gain_rows(
    previous_rows: list[dict[str, Any]],
    fresh_rows: list[dict[str, Any]],
    affected: set[tuple[int, int]],
) -> list[dict[str, Any]]:
    merged: dict[tuple[int, int], dict[str, Any]] = {}
    for row in previous_rows:
        key = (int(row["voice_id"]), int(row["bar_index"]))
        if key not in affected:
            merged[key] = copy.deepcopy(row)
    for row in fresh_rows:
        key = (int(row["voice_id"]), int(row["bar_index"]))
        merged[key] = copy.deepcopy(row)
    return [merged[key] for key in sorted(merged, key=lambda item: (item[1], item[0]))]


def _merge_jumps(
    previous_jumps: list[dict[str, Any]],
    fresh_jumps: list[dict[str, Any]],
    recomputed_cells: set[tuple[int, int]],
) -> list[dict[str, Any]]:
    kept = [
        copy.deepcopy(row)
        for row in previous_jumps
        if (int(row["voice_id"]), int(row["bar_index"])) not in recomputed_cells
    ]
    kept.extend(copy.deepcopy(row) for row in fresh_jumps)
    kept.sort(key=_jump_sort_key)
    return kept


def load_baseline_for_adjust(output_dir: str | Path) -> dict[str, Any]:
    """Load the latest snapshot and PCM as the incremental baseline."""

    output_dir = Path(output_dir)
    generated = load_generated(output_dir)
    config = generated["config"].clone()
    store = SnapshotStore(output_dir)
    snapshot = store.load_latest()
    if snapshot is None:
        raise ConfigError("no snapshot found; run analysis first")
    score = generated["score"]
    cells = list(snapshot.get("cells", []))
    for cell in cells:
        config.bar_by_index(int(cell["bar_index"])).targets_db[
            int(cell["voice_id"])
        ] = float(cell["target_db"])
    gain_rows = [copy.deepcopy(cell) for cell in cells]
    gain_delta_map = {
        (int(cell["voice_id"]), int(cell["bar_index"])): float(
            cell.get("gain_delta_db", 0.0)
        )
        for cell in cells
    }
    measurement_map = _measurement_map_from_cells(cells)
    measurement_rows = list(measurement_map.values())
    jumps = copy.deepcopy(snapshot.get("jumps", []))
    gained_int16: dict[int, np.ndarray] = {}
    for voice_id in sorted(config.voice_ids):
        entry = snapshot.get("gained_pcm", {}).get("voices", {}).get(str(voice_id))
        if entry and entry.get("npy"):
            path = output_dir / entry["npy"]
        else:
            path = output_dir / "gained" / f"voice_{voice_id}.npy"
        if not path.exists():
            raise ConfigError(
                f"missing baseline gained PCM for voice {voice_id}: {path}"
            )
        gained_int16[voice_id] = np.load(path, allow_pickle=False).astype(np.int16)
    masking_path = output_dir / "analysis" / "masking.json"
    if masking_path.exists():
        masking = json.loads(masking_path.read_text(encoding="utf-8"))
    else:
        masking = {
            "masking": [],
            "coverage": copy.deepcopy(snapshot.get("weak_coverage", [])),
            "summary": copy.deepcopy(snapshot.get("masking_summary", {})),
        }
    return {
        **generated,
        "config": config,
        "measurement_map": measurement_map,
        "measurements": measurement_rows,
        "gain_rows": gain_rows,
        "gain_map": gain_map_from_rows(gain_rows),
        "gain_delta_map": gain_delta_map,
        "limits": limits_from_rows(gain_rows),
        "jumps": jumps,
        "jump_summary": copy.deepcopy(snapshot.get("jump_summary", {})),
        "measurement_check": copy.deepcopy(snapshot.get("measurement_check", {})),
        "masking": masking,
        "effect_summary": copy.deepcopy(snapshot.get("effect_summary", {})),
        "gained": {
            "gained_int16": gained_int16,
            "gained_float": {
                voice_id: array.astype(np.float64) / 32767.0
                for voice_id, array in gained_int16.items()
            },
            "mix_int16": np.load(output_dir / "gained" / "mix.npy", allow_pickle=False).astype(np.int16)
            if (output_dir / "gained" / "mix.npy").exists()
            else np.zeros(config.total_samples, dtype=np.int16),
            "ceiling_linear": 10.0
            ** (config.gain_limits.ceiling_dbfs / 20.0),
            "ceiling_dbfs": config.gain_limits.ceiling_dbfs,
            "actual_peak_linear": {
                voice_id: float(np.max(np.abs(array.astype(np.float64) / 32767.0)))
                for voice_id, array in gained_int16.items()
            },
            "mix_scale": 1.0,
        },
        "snapshot": snapshot,
        "output_dir": output_dir,
    }


def run_incremental(
    base: dict[str, Any],
    adjustment: Adjustment,
    output_dir: str | Path | None = None,
    *,
    save_snapshot: bool = True,
    write_outputs: bool = True,
) -> dict[str, Any]:
    """Apply one voice/bars adjustment, recompute only dependencies, and compare."""

    output_dir = Path(output_dir or base["output_dir"])
    config: Config = base["config"]
    score: Score = base["score"]
    if adjustment.voice_id not in config.voice_ids:
        raise ConfigError(f"unknown adjustment voice {adjustment.voice_id}")
    bar_indices = adjustment.bar_indices(config)
    for bar_index in bar_indices:
        if bar_index not in config.bar_indices:
            raise ConfigError(f"unknown adjustment bar {bar_index}")
    affected = {(adjustment.voice_id, bar_index) for bar_index in bar_indices}

    adjusted_config = config.clone()
    if adjustment.target_db is not None:
        for bar_index in bar_indices:
            adjusted_config.bar_by_index(bar_index).targets_db[adjustment.voice_id] = float(
                adjustment.target_db
            )
    base_delta_map = {
        key: float(value)
        for key, value in (base.get("gain_delta_map") or {}).items()
    }
    if not base_delta_map:
        base_delta_map = {
            (int(row["voice_id"]), int(row["bar_index"])): float(
                row.get("gain_delta_db", 0.0)
            )
            for row in base.get("gain_rows", [])
        }
    effective_delta_map = dict(base_delta_map)
    for key in affected:
        if adjustment.target_db is not None:
            effective_delta_map[key] = float(adjustment.gain_delta_db)
        else:
            effective_delta_map[key] = float(
                base_delta_map.get(key, 0.0) + adjustment.gain_delta_db
            )
    gain_delta_map = {
        key: effective_delta_map.get(key, 0.0) for key in affected
    }

    # Incremental measurement: refresh only affected cells.
    local_measurement_map = dict(base["measurement_map"])
    fresh_measurements = _measure_cells(
        adjusted_config,
        base["stems_float"],
        base.get("truth_rows", []),
        affected,
    )
    local_measurement_map.update(fresh_measurements)
    local_measurement_rows = [
        local_measurement_map[key] for key in sorted(local_measurement_map, key=lambda item: (item[1], item[0]))
    ]

    fresh_gain_rows = solve_all(
        adjusted_config,
        local_measurement_map,
        score,
        gain_delta_map=gain_delta_map,
        cells=affected,
    )
    for row in fresh_gain_rows:
        key = (int(row["voice_id"]), int(row["bar_index"]))
        _enrich_gain_row(row, local_measurement_map[key], score, adjusted_config)
    local_gain_rows = _merge_gain_rows(
        base["gain_rows"], fresh_gain_rows, affected
    )
    local_gain_map = gain_map_from_rows(local_gain_rows)

    # Incremental PCM application: only affected slices are multiplied.
    local_gained = apply_gains(
        adjusted_config,
        base["stems_float"],
        local_gain_rows,
        previous_gained_int16=base["gained"]["gained_int16"],
        changed_cells=affected,
    )

    detection_cells = detection_cells_for_change(
        adjusted_config, adjustment.voice_id, bar_indices
    )
    fresh_jumps: list[dict[str, Any]] = []
    for voice_id, bar_index in sorted(detection_cells, key=lambda item: (item[1], item[0])):
        fresh_jumps.extend(
            detect_for_cell(
                adjusted_config,
                score,
                local_gained["gained_float"],
                voice_id,
                bar_index,
            )
        )
    local_jumps = _merge_jumps(base.get("jumps", []), fresh_jumps, detection_cells)

    # Full recomputation from the same score and source PCM.
    full_measurements, full_measurement_map = measure_all(
        adjusted_config,
        base["stems_float"],
        base.get("truth_rows", []),
    )
    full_gain_rows = solve_all(
        adjusted_config,
        full_measurement_map,
        score,
        gain_delta_map=effective_delta_map,
    )
    for row in full_gain_rows:
        measurement = full_measurement_map[(int(row["voice_id"]), int(row["bar_index"]))]
        row["frame_count"] = int(measurement["frame_count"])
        row["measurement_loudness_db"] = float(measurement["loudness_db"])
        if "true_loudness_db" in measurement:
            row["true_loudness_db"] = float(measurement["true_loudness_db"])
    full_gained = apply_gains(adjusted_config, base["stems_float"], full_gain_rows)
    full_jumps, full_jump_summary = detect_all(
        adjusted_config, score, full_gained["gained_float"]
    )

    comparison = compare_pcm_samplewise(score, local_gained, full_gained)
    analysis_equivalence = _analysis_equivalence(local_gain_rows, full_gain_rows)
    detection_equivalent = [
        dict(row) for row in local_jumps
    ] == [dict(row) for row in full_jumps]

    local_effect = _effect_summary(
        adjusted_config,
        local_measurement_rows,
        local_gain_rows,
        base["masking"],
        local_jumps,
        local_gained,
    )
    local_effect["jump_summary"] = {
        "total": len(local_jumps),
        "bar_boundary": sum(1 for row in local_jumps if row["kind"] == "bar_boundary"),
        "weak_start": sum(1 for row in local_jumps if row["kind"] == "weak_start"),
        "weak_end": sum(1 for row in local_jumps if row["kind"] == "weak_end"),
        "weak_internal": sum(1 for row in local_jumps if row["kind"] == "weak_internal"),
    }

    store = SnapshotStore(output_dir)
    previous_snapshot = base.get("snapshot") or store.load_latest()
    next_version = store.next_version(previous_snapshot)
    local_gained_pcm = (
        _gained_pcm_metadata(
            output_dir,
            adjusted_config,
            local_gained,
            relative_dir=f"incremental/local_gained_v{next_version:04d}",
        )
        if write_outputs
        else {
            "voices": {
                str(voice_id): {
                    "sha256": sha256_array(local_gained["gained_int16"][voice_id]),
                    "samples": int(local_gained["gained_int16"][voice_id].shape[0]),
                    "peak_linear": local_gained["actual_peak_linear"][voice_id],
                }
                for voice_id in sorted(local_gained["gained_int16"])
            },
            "mix": {
                "sha256": sha256_array(local_gained["mix_int16"]),
                "samples": int(local_gained["mix_int16"].shape[0]),
                "global_scale": local_gained["mix_scale"],
            },
            "ceiling_dbfs": adjusted_config.gain_limits.ceiling_dbfs,
        }
    )
    local_bars = [bar.to_dict() for bar in sorted(adjusted_config.bars, key=lambda item: item.index)]
    local_snapshot_base = build_snapshot(
        config=adjusted_config,
        bars=local_bars,
        gain_rows=local_gain_rows,
        masking=base["masking"],
        jumps=local_jumps,
        jump_summary={
            **base.get("jump_summary", {}),
            **local_effect["jump_summary"],
        },
        measurement_check=base.get("measurement_check", {}),
        gained_pcm=local_gained_pcm,
        effect_summary=local_effect,
        version=0,
    )
    if save_snapshot:
        local_snapshot = store.save(local_snapshot_base, previous=previous_snapshot)
        snapshot_diff = diff_snapshots(previous_snapshot, local_snapshot)
        dump_json(output_dir / "snapshots" / "changes.json", snapshot_diff)
    else:
        local_snapshot = local_snapshot_base
        snapshot_diff = diff_snapshots(previous_snapshot, local_snapshot)

    affected_info = {
        "voice_id": adjustment.voice_id,
        "bar_indices": bar_indices,
        "primary_affected_cells": [
            {"voice_id": voice_id, "bar_index": bar_index}
            for voice_id, bar_index in sorted(affected, key=lambda item: (item[1], item[0]))
        ],
        "detection_dependency_cells": [
            {"voice_id": voice_id, "bar_index": bar_index}
            for voice_id, bar_index in sorted(
                detection_cells, key=lambda item: (item[1], item[0])
            )
        ],
        "recomputed_measurement_cells": len(affected),
        "reused_measurement_cells": len(local_measurement_map) - len(affected),
        "recomputed_gain_cells": len(affected),
        "reused_gain_cells": len(local_gain_rows) - len(affected),
        "recomputed_detection_cells": len(detection_cells),
        "reused_jump_entries": len(local_jumps) - len(fresh_jumps),
        "pcm_slices_recomputed": len(affected),
    }
    summary = {
        "adjustment": adjustment.to_dict(),
        "affected": affected_info,
        "comparison": comparison,
        "analysis_equivalence": analysis_equivalence,
        "detection_equivalent": bool(detection_equivalent),
        "snapshot_version_before": None if previous_snapshot is None else previous_snapshot.get("version"),
        "snapshot_version_after": local_snapshot.get("version"),
        "snapshot_changes": snapshot_diff,
        "local_effect_summary": local_effect,
    }
    if write_outputs:
        incremental_dir = output_dir / "incremental"
        dump_json(incremental_dir / "adjustment.json", adjustment.to_dict())
        dump_json(incremental_dir / "affected.json", affected_info)
        dump_json(
            incremental_dir / "gains.json",
            {
                "config_fingerprint": adjusted_config.fingerprint(),
                "rows": local_gain_rows,
            },
        )
        dump_json(
            incremental_dir / "full_recompute_gains.json",
            {
                "config_fingerprint": adjusted_config.fingerprint(),
                "rows": full_gain_rows,
            },
        )
        dump_json(incremental_dir / "comparison.json", comparison)
        dump_json(incremental_dir / "analysis_equivalence.json", analysis_equivalence)
        dump_json(incremental_dir / "summary.json", summary)
        dump_json(incremental_dir / "full_jumps.json", {
            "rows": full_jumps,
            "summary": full_jump_summary,
        })
    return {
        "adjustment": adjustment,
        "adjusted_config": adjusted_config,
        "affected": affected_info,
        "local_measurements": local_measurement_rows,
        "local_gain_rows": local_gain_rows,
        "full_gain_rows": full_gain_rows,
        "local_gained": local_gained,
        "full_gained": full_gained,
        "local_jumps": local_jumps,
        "full_jumps": full_jumps,
        "comparison": comparison,
        "analysis_equivalence": analysis_equivalence,
        "detection_equivalent": bool(detection_equivalent),
        "snapshot": local_snapshot,
        "snapshot_diff": snapshot_diff,
        "summary": summary,
    }
