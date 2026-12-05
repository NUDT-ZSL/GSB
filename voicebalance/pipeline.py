"""End-to-end generation, analysis, gaining, and output persistence."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from .config import Config, dump_json, load_config
from .detect import detect_all
from .gains import (
    apply_gains,
    gain_map_from_rows,
    limits_from_rows,
    solve_all,
)
from .generator import generate_sample
from .measure import masking_analysis, measure_all
from .pcm import (
    read_wav,
    save_npy,
    sha256_array,
    sha256_file,
    write_wav,
)
from .score import Score, resolve_score
from .snapshot import SnapshotStore, build_snapshot, diff_snapshots


def _write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def measurement_check(
    config: Config,
    measurements: list[dict[str, Any]],
) -> dict[str, Any]:
    rows = [
        row
        for row in measurements
        if "true_loudness_db" in row and "loudness_error_db" in row
    ]
    if not rows:
        return {
            "ok": False,
            "reason": "no embedded truth power was available",
            "cells": 0,
            "tolerance_db": config.measurement.verification_tolerance_db,
        }
    max_abs_error = max(abs(float(row["loudness_error_db"])) for row in rows)
    worst = max(rows, key=lambda row: abs(float(row["loudness_error_db"])))
    return {
        "ok": max_abs_error <= config.measurement.verification_tolerance_db,
        "tolerance_db": config.measurement.verification_tolerance_db,
        "cells": len(rows),
        "max_abs_error_db": max_abs_error,
        "worst_cell": {
            "voice_id": int(worst["voice_id"]),
            "bar_index": int(worst["bar_index"]),
            "measured_loudness_db": float(worst["loudness_db"]),
            "true_loudness_db": float(worst["true_loudness_db"]),
            "error_db": float(worst["loudness_error_db"]),
        },
    }


def _effect_summary(
    config: Config,
    measurements: list[dict[str, Any]],
    gain_rows: list[dict[str, Any]],
    masking: dict[str, Any],
    jumps: list[dict[str, Any]],
    gained: dict[str, Any],
) -> dict[str, Any]:
    limited = [row for row in gain_rows if row["limited"]]
    target_reached = [row for row in gain_rows if row["target_reached"]]
    return {
        "bars": len(config.bars),
        "voices": len(config.voices),
        "cells": len(gain_rows),
        "measurement_cells": len(measurements),
        "target_reached_cells": len(target_reached),
        "target_missed_cells": len(gain_rows) - len(target_reached),
        "peak_limited_cells": sum(1 for row in gain_rows if row["peak_limited"]),
        "max_gain_limited_cells": sum(
            1 for row in gain_rows if row["max_gain_limited"]
        ),
        "min_gain_limited_cells": sum(
            1 for row in gain_rows if row["min_gain_limited"]
        ),
        "dynamic_range_exceeded_cells": sum(
            1 for row in gain_rows if row["dynamic_range_exceeded"]
        ),
        "limited_cells": len(limited),
        "jump_events": len(jumps),
        "weak_segments_total": masking["summary"]["weak_segments_total"],
        "weak_segments_covered": masking["summary"]["weak_segments_covered"],
        "all_weak_segments_covered": masking["summary"][
            "all_weak_segments_covered"
        ],
        "output_sample_peak": max(
            (float(np.max(np.abs(array))) for array in gained["gained_float"].values()),
            default=0.0,
        ),
        "ceiling_linear": gained["ceiling_linear"],
        "ceiling_dbfs": gained["ceiling_dbfs"],
        "all_samples_within_ceiling": all(
            float(np.max(np.abs(array))) <= gained["ceiling_linear"] + 1e-9
            for array in gained["gained_float"].values()
        ),
    }


def _gained_pcm_metadata(
    output_dir: Path,
    config: Config,
    gained: dict[str, Any],
    relative_dir: str = "gained",
    mirror_latest: bool = True,
) -> dict[str, Any]:
    def write_set(target_dir: Path) -> dict[str, Any]:
        target_dir.mkdir(parents=True, exist_ok=True)
        local_voices: dict[str, Any] = {}
        for voice_id in sorted(gained["gained_int16"]):
            npy_path = target_dir / f"voice_{voice_id}.npy"
            wav_path = target_dir / f"voice_{voice_id}.wav"
            save_npy(npy_path, gained["gained_int16"][voice_id])
            write_wav(wav_path, gained["gained_int16"][voice_id], config.sample_rate)
            local_voices[str(voice_id)] = {
                "npy": str(npy_path.relative_to(output_dir)),
                "wav": str(wav_path.relative_to(output_dir)),
                "sha256": sha256_file(npy_path),
                "samples": int(gained["gained_int16"][voice_id].shape[0]),
                "peak_linear": gained["actual_peak_linear"][voice_id],
            }
        mix_npy = target_dir / "mix.npy"
        mix_wav = target_dir / "mix.wav"
        save_npy(mix_npy, gained["mix_int16"])
        write_wav(mix_wav, gained["mix_int16"], config.sample_rate)
        metadata = {
            "voices": local_voices,
            "mix": {
                "npy": str(mix_npy.relative_to(output_dir)),
                "wav": str(mix_wav.relative_to(output_dir)),
                "sha256": sha256_file(mix_npy),
                "samples": int(gained["mix_int16"].shape[0]),
                "global_scale": gained["mix_scale"],
            },
            "ceiling_dbfs": config.gain_limits.ceiling_dbfs,
            "ceiling_linear": gained["ceiling_linear"],
        }
        dump_json(
            target_dir / "meta.json",
            {
                **metadata,
                "source_dir": relative_dir,
            },
        )
        return metadata

    metadata = write_set(output_dir / relative_dir)
    if mirror_latest and relative_dir != "gained":
        write_set(output_dir / "gained")
    return metadata


def _write_analysis_outputs(
    output_dir: Path,
    config: Config,
    bars: list[dict[str, Any]],
    measurements: list[dict[str, Any]],
    masking: dict[str, Any],
    gain_rows: list[dict[str, Any]],
    limits: list[dict[str, Any]],
    jumps: list[dict[str, Any]],
    jump_summary: dict[str, Any],
    check: dict[str, Any],
    effect: dict[str, Any],
) -> None:
    analysis_dir = output_dir / "analysis"
    analysis_dir.mkdir(parents=True, exist_ok=True)
    dump_json(analysis_dir / "measurements.json", {
        "config_fingerprint": config.fingerprint(),
        "rows": measurements,
        "check": check,
    })
    dump_json(analysis_dir / "masking.json", masking)
    dump_json(analysis_dir / "gains.json", {
        "config_fingerprint": config.fingerprint(),
        "rows": gain_rows,
    })
    dump_json(analysis_dir / "levels.json", {
        "config_fingerprint": config.fingerprint(),
        "rows": [
            {
                "bar_index": row["bar_index"],
                "voice_id": row["voice_id"],
                "role": row["role"],
                "input_loudness_db": row["input_loudness_db"],
                "target_db": row["target_db"],
                "applied_gain_db": row["applied_gain_db"],
                "output_loudness_db": row["output_loudness_db"],
                "output_peak": row["output_peak"],
                "output_peak_dbfs": row["output_peak_dbfs"],
                "peak_margin_db": row["peak_margin_db"],
                "target_error_db": row["target_error_db"],
                "peak_limited": row["peak_limited"],
                "dynamic_range_db": row["dynamic_range_db"],
                "dynamic_range_limit_db": row["dynamic_range_limit_db"],
                "dynamic_range_exceeded": row["dynamic_range_exceeded"],
                "limited": row["limited"],
            }
            for row in gain_rows
        ],
    })
    dump_json(analysis_dir / "limits.json", {"rows": limits})
    dump_json(analysis_dir / "jumps.json", {
        "rows": jumps,
        "summary": jump_summary,
    })
    dump_json(analysis_dir / "effect_summary.json", effect)
    dump_json(analysis_dir / "measurement_check.json", check)
    dump_json(analysis_dir / "bars.json", bars)

    _write_csv(
        analysis_dir / "loudness.csv",
        measurements,
        [
            "bar_index",
            "voice_id",
            "role",
            "start_sample",
            "end_sample",
            "frame_count",
            "power",
            "energy",
            "rms",
            "loudness_db",
            "peak",
            "peak_dbfs",
            "dynamic_range_db",
            "true_power",
            "true_loudness_db",
            "power_error_db",
            "loudness_error_db",
        ],
    )
    _write_csv(
        analysis_dir / "gains.csv",
        gain_rows,
        [
            "bar_index",
            "voice_id",
            "role",
            "target_db",
            "input_loudness_db",
            "required_gain_db",
            "gain_delta_db",
            "applied_gain_db",
            "peak_limit_gain_db",
            "gain_limited_by",
            "output_loudness_db",
            "target_error_db",
            "output_peak",
            "output_peak_dbfs",
            "peak_margin_db",
            "peak_limited",
            "dynamic_range_db",
            "dynamic_range_limit_db",
            "dynamic_range_exceeded",
            "limited",
            "recommended_target_db_range",
            "recommended_gain_db_range",
        ],
    )
    _write_csv(
        analysis_dir / "levels.csv",
        [
            {
                "bar_index": row["bar_index"],
                "voice_id": row["voice_id"],
                "role": row["role"],
                "input_loudness_db": row["input_loudness_db"],
                "target_db": row["target_db"],
                "applied_gain_db": row["applied_gain_db"],
                "output_loudness_db": row["output_loudness_db"],
                "output_peak": row["output_peak"],
                "output_peak_dbfs": row["output_peak_dbfs"],
                "peak_limited": row["peak_limited"],
                "dynamic_range_db": row["dynamic_range_db"],
                "dynamic_range_limit_db": row["dynamic_range_limit_db"],
                "dynamic_range_exceeded": row["dynamic_range_exceeded"],
                "limited": row["limited"],
            }
            for row in gain_rows
        ],
        [
            "bar_index",
            "voice_id",
            "role",
            "input_loudness_db",
            "target_db",
            "applied_gain_db",
            "output_loudness_db",
            "output_peak",
            "output_peak_dbfs",
            "peak_limited",
            "dynamic_range_db",
            "dynamic_range_limit_db",
            "dynamic_range_exceeded",
            "limited",
        ],
    )
    _write_csv(
        analysis_dir / "masking.csv",
        masking["masking"],
        [
            "bar_index",
            "voice_id",
            "role",
            "is_melody_reference",
            "reference_voice_id",
            "reference_loudness_db",
            "voice_loudness_db",
            "masking_db",
            "masked",
            "weak_overlap",
            "weak_ids",
            "weak_attenuation_db",
            "measured_weak_visibility",
        ],
    )
    _write_csv(
        analysis_dir / "weak_coverage.csv",
        masking["coverage"],
        [
            "weak_id",
            "voice_id",
            "bar_index",
            "start_sample",
            "end_sample",
            "attenuation_db",
            "present_in_masking_manifest",
            "present_in_non_melody_entries",
            "masking_db",
            "measured_loudness_db",
            "reference_loudness_db",
            "visible_after_measurement",
        ],
    )
    _write_csv(
        analysis_dir / "limits.csv",
        limits,
        [
            "bar_index",
            "voice_id",
            "role",
            "applied_gain_db",
            "gain_limited_by",
            "peak_limited",
            "dynamic_range_exceeded",
            "dynamic_range_db",
            "dynamic_range_limit_db",
            "recommendation_codes",
            "recommended_target_db_range",
            "recommended_gain_db_range",
        ],
    )
    _write_csv(
        analysis_dir / "jumps.csv",
        jumps,
        [
            "kind",
            "position",
            "voice_id",
            "bar_index",
            "adjacent_bar_index",
            "weak_id",
            "level_before_db",
            "level_after_db",
            "level_jump_db",
            "sample_jump",
            "reasons",
        ],
    )


def build_full_analysis(
    config: Config,
    output_dir: str | Path,
    *,
    sample: dict[str, Any] | None = None,
    write_outputs: bool = True,
    gained_relative_dir: str = "gained",
) -> dict[str, Any]:
    """Generate (unless supplied) and run the complete analysis chain."""

    output_dir = Path(output_dir)
    generated = sample or generate_sample(config, output_dir)
    score: Score = generated["score"]
    stems_float = generated["stems_float"]
    measurements, measurement_map = measure_all(
        config,
        stems_float,
        generated["truth_rows"],
        include_frames=True,
    )
    masking = masking_analysis(config, measurements, measurement_map, score)
    gain_rows = solve_all(config, measurement_map, score)
    for row in gain_rows:
        measurement = measurement_map[(int(row["voice_id"]), int(row["bar_index"]))]
        row["frame_count"] = int(measurement["frame_count"])
        row["measurement_loudness_db"] = float(measurement["loudness_db"])
        if "true_loudness_db" in measurement:
            row["true_loudness_db"] = float(measurement["true_loudness_db"])
    gain_map = gain_map_from_rows(gain_rows)
    limits = limits_from_rows(gain_rows)
    gained = apply_gains(config, stems_float, gain_rows)
    jumps, jump_summary = detect_all(config, score, gained["gained_float"])
    check = measurement_check(config, measurements)
    effect = _effect_summary(
        config, measurements, gain_rows, masking, jumps, gained
    )
    bars = [bar.to_dict() for bar in sorted(config.bars, key=lambda item: item.index)]

    gained_pcm = (
        _gained_pcm_metadata(
            output_dir,
            config,
            gained,
            relative_dir=gained_relative_dir,
        )
        if write_outputs
        else {
            "voices": {
                str(voice_id): {
                    "sha256": sha256_array(gained["gained_int16"][voice_id]),
                    "samples": int(gained["gained_int16"][voice_id].shape[0]),
                    "peak_linear": gained["actual_peak_linear"][voice_id],
                }
                for voice_id in sorted(gained["gained_int16"])
            },
            "mix": {
                "sha256": sha256_array(gained["mix_int16"]),
                "samples": int(gained["mix_int16"].shape[0]),
                "global_scale": gained["mix_scale"],
            },
            "ceiling_dbfs": config.gain_limits.ceiling_dbfs,
        }
    )

    if write_outputs:
        _write_analysis_outputs(
            output_dir,
            config,
            bars,
            measurements,
            masking,
            gain_rows,
            limits,
            jumps,
            jump_summary,
            check,
            effect,
        )

    result = {
        "config": config,
        "score": score,
        "output_dir": output_dir,
        "generated": generated,
        "stems_int16": generated["stems_int16"],
        "stems_float": stems_float,
        "mix_int16": generated["mix_int16"],
        "mix_float": generated["mix_float"],
        "truth": generated["truth"],
        "truth_rows": generated["truth_rows"],
        "bars": bars,
        "measurements": measurements,
        "measurement_map": measurement_map,
        "masking": masking,
        "gain_rows": gain_rows,
        "gain_map": gain_map,
        "limits": limits,
        "gained": gained,
        "jumps": jumps,
        "jump_summary": jump_summary,
        "measurement_check": check,
        "effect_summary": effect,
        "gained_pcm": gained_pcm,
    }
    return result


def analyze_generated(
    config: Config,
    output_dir: str | Path,
    *,
    sample: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run full analysis and save a versioned snapshot plus baseline diff."""

    output_dir = Path(output_dir)
    store = SnapshotStore(output_dir)
    previous = store.load_latest()
    next_version = store.next_version(previous)
    result = build_full_analysis(
        config,
        output_dir,
        sample=sample,
        write_outputs=True,
        gained_relative_dir=f"snapshots/gained_v{next_version:04d}",
    )
    base_snapshot = build_snapshot(
        config=config,
        bars=result["bars"],
        gain_rows=result["gain_rows"],
        masking=result["masking"],
        jumps=result["jumps"],
        jump_summary=result["jump_summary"],
        measurement_check=result["measurement_check"],
        gained_pcm=result["gained_pcm"],
        effect_summary=result["effect_summary"],
        version=0,
    )
    snapshot = store.save(base_snapshot, previous=previous)
    diff = diff_snapshots(previous, snapshot)
    dump_json(output_dir / "snapshots" / "changes.json", diff)
    result["snapshot"] = snapshot
    result["previous_snapshot"] = previous
    result["snapshot_diff"] = diff
    return result


def analyze_config(config: Config, output_dir: str | Path) -> dict[str, Any]:
    return analyze_generated(config, output_dir)


def load_generated(output_dir: str | Path) -> dict[str, Any]:
    """Load configuration, quantized stems, score, and truth from disk."""

    output_dir = Path(output_dir)
    config = load_config(output_dir / "config.json")
    score = resolve_score(config)
    truth_path = output_dir / "truth.json"
    truth = json.loads(truth_path.read_text(encoding="utf-8")) if truth_path.exists() else {}
    stems_float: dict[int, np.ndarray] = {}
    stems_int16: dict[int, np.ndarray] = {}
    for voice_id in sorted(config.voice_ids):
        npy_path = output_dir / "voices" / f"voice_{voice_id}.npy"
        if not npy_path.exists():
            raise FileNotFoundError(f"missing voice PCM: {npy_path}")
        float_array = np.load(npy_path, allow_pickle=False).astype(np.float64)
        stems_float[voice_id] = float_array
        wav_path = output_dir / "voices" / f"voice_{voice_id}.wav"
        if wav_path.exists():
            stems_int16[voice_id], _ = read_wav(wav_path)
        else:
            from .pcm import float_to_int16

            stems_int16[voice_id] = float_to_int16(float_array)
    mix_float = np.load(output_dir / "mix.npy", allow_pickle=False).astype(np.float64) if (output_dir / "mix.npy").exists() else np.zeros(config.total_samples)
    mix_int16_path = output_dir / "mix.wav"
    if mix_int16_path.exists():
        mix_int16, _ = read_wav(mix_int16_path)
    else:
        from .pcm import float_to_int16

        mix_int16 = float_to_int16(mix_float)
    return {
        "config": config,
        "score": score,
        "stems_float": stems_float,
        "stems_int16": stems_int16,
        "mix_float": mix_float,
        "mix_int16": mix_int16,
        "truth": truth,
        "truth_rows": truth.get("cells", []),
    }
