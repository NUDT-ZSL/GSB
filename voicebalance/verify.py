"""Acceptance checks for loudness, gain, peak, masking, and incrementality."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .config import Config, dump_json
from .gains import apply_gains, solve_all
from .generator import generate_voice_signals
from .incremental import Adjustment, run_incremental
from .measure import measure_bar
from .pipeline import build_full_analysis, load_generated
from .score import resolve_score


def _sine_config(
    *,
    amplitude: float,
    target_db: float,
    seed: int = 12345,
) -> Config:
    raw = {
        "name": f"sine_amp_{amplitude}",
        "seed": seed,
        "sample_rate": 48000,
        "beats_per_second": 2.0,
        "bars": [
            {
                "index": 1,
                "beats": 4,
                "melody_voice": 1,
                "targets_db": {"1": target_db},
                "dynamic_range_limit_db": 100.0,
            }
        ],
        "voices": [
            {
                "id": 1,
                "name": "pure_sine",
                "gain_db": 0.0,
                "notes": [
                    {
                        "bar": 1,
                        "pitch": 69,
                        "start_beat": 0.0,
                        "duration_beats": 4.0,
                        "amplitude": amplitude,
                    }
                ],
            }
        ],
        "weak_segments": [],
        "measurement": {
            "window_length": 1024,
            "hop_length": 256,
            "verification_tolerance_db": 0.05,
        },
        "gain_limits": {
            "ceiling_dbfs": -1.0,
            "min_gain_db": -24.0,
            "max_gain_db": 24.0,
            "target_tolerance_db": 0.05,
        },
    }
    return Config.from_dict(raw)


def _sine_gain_check(
    *,
    amplitude: float,
    target_db: float,
    expect_peak_limited: bool,
) -> dict[str, Any]:
    config = _sine_config(amplitude=amplitude, target_db=target_db)
    score = resolve_score(config)
    stems_int16, stems_float, _ = generate_voice_signals(config, score)
    bar = config.bars[0]
    measured = measure_bar(
        config, stems_float[1], bar.start_sample, bar.end_sample
    )
    measurement_map = {(1, bar.index): {**measured, "bar_index": bar.index, "voice_id": 1}}
    gain_rows = solve_all(config, measurement_map, score)
    gained = apply_gains(config, stems_float, gain_rows)
    actual = measure_bar(
        config, gained["gained_float"][1], bar.start_sample, bar.end_sample
    )
    actual_peak = float(np.max(np.abs(gained["gained_float"][1])))
    row = gain_rows[0]
    ceiling = 10.0 ** (config.gain_limits.ceiling_dbfs / 20.0)
    target_error = float(actual["loudness_db"]) - float(target_db)
    peak_ok = actual_peak <= ceiling + 1e-9
    if expect_peak_limited:
        target_ok = bool(row["peak_limited"]) and abs(target_error) > 0.1
    else:
        target_ok = abs(target_error) <= 0.06 and bool(row["target_reached"])
    return {
        "passed": bool(peak_ok and target_ok),
        "amplitude": amplitude,
        "target_db": target_db,
        "expected_peak_limited": expect_peak_limited,
        "input_loudness_db": float(measured["loudness_db"]),
        "required_gain_db": float(row["required_gain_db"]),
        "applied_gain_db": float(row["applied_gain_db"]),
        "peak_limited": bool(row["peak_limited"]),
        "actual_output_loudness_db": float(actual["loudness_db"]),
        "target_error_db": target_error,
        "output_peak_linear": actual_peak,
        "output_peak_dbfs": 20.0 * np.log10(max(actual_peak, 1e-30)),
        "ceiling_linear": ceiling,
        "ceiling_dbfs": config.gain_limits.ceiling_dbfs,
        "peak_within_ceiling": bool(peak_ok),
        "target_expected": bool(target_ok),
    }


def _check(name: str, passed: bool, detail: Any) -> dict[str, Any]:
    return {"name": name, "passed": bool(passed), "detail": detail}


def run_acceptance_checks(
    config: Config,
    output_dir: str | Path,
    *,
    write_report: bool = True,
) -> dict[str, Any]:
    """Run the archive acceptance suite and optionally persist a report."""

    output_dir = Path(output_dir)
    checks: list[dict[str, Any]] = []
    if not (output_dir / "voices" / "voice_1.npy").exists():
        from .generator import generate_sample

        generated = generate_sample(config, output_dir)
    else:
        generated = load_generated(output_dir)

    full = build_full_analysis(
        config,
        output_dir,
        sample=generated,
        write_outputs=False,
    )
    checks.append(
        _check(
            "embedded_bar_power_loudness_match",
            bool(full["measurement_check"]["ok"]),
            full["measurement_check"],
        )
    )
    ceiling = full["gained"]["ceiling_linear"]
    max_peak = max(
        float(np.max(np.abs(array)))
        for array in full["gained"]["gained_float"].values()
    )
    checks.append(
        _check(
            "all_output_samples_within_ceiling",
            max_peak <= ceiling + 1e-9,
            {
                "max_output_peak_linear": max_peak,
                "ceiling_linear": ceiling,
                "ceiling_dbfs": config.gain_limits.ceiling_dbfs,
            },
        )
    )
    limit_ok = all(
        float(row["output_peak"]) <= ceiling + 1e-9
        for row in full["gain_rows"]
    )
    checks.append(
        _check(
            "peak_limited_cells_do_not_overrun",
            limit_ok,
            {
                "cells_checked": len(full["gain_rows"]),
                "ceiling_linear": ceiling,
            },
        )
    )
    target_rows = [row for row in full["gain_rows"] if row["target_reached"]]
    max_target_error = max(
        (abs(float(row["target_error_db"])) for row in target_rows), default=0.0
    )
    checks.append(
        _check(
            "reachable_targets_are_met",
            max_target_error <= config.gain_limits.target_tolerance_db + 1e-6,
            {
                "target_reached_cells": len(target_rows),
                "max_abs_target_error_db": max_target_error,
                "tolerance_db": config.gain_limits.target_tolerance_db,
            },
        )
    )
    checks.append(
        _check(
            "weak_segments_appear_in_masking_manifest",
            bool(full["masking"]["summary"]["all_weak_segments_covered"]),
            full["masking"]["summary"],
        )
    )
    checks.append(
        _check(
            "weak_segments_are_measurably_masked",
            bool(full["masking"]["summary"]["all_weak_segments_visible"]),
            full["masking"]["summary"],
        )
    )
    weak_jump_hits = {
        event_id
        for row in full["jumps"]
        for event_id in [row.get("weak_id")]
        if event_id is not None
    }
    expected_weak_ids = {event.id for event in full["score"].weak_events}
    checks.append(
        _check(
            "weak_boundary_or_internal_jumps_detected",
            bool(expected_weak_ids) and expected_weak_ids.issubset(weak_jump_hits),
            {
                "expected_weak_ids": sorted(expected_weak_ids),
                "detected_weak_ids": sorted(weak_jump_hits),
                "jump_events": len(full["jumps"]),
            },
        )
    )

    sine_ok = _sine_gain_check(
        amplitude=0.20, target_db=-12.0, expect_peak_limited=False
    )
    checks.append(_check("pure_sine_target_and_peak", sine_ok["passed"], sine_ok))
    sine_peak = _sine_gain_check(
        amplitude=0.60, target_db=-3.0, expect_peak_limited=True
    )
    checks.append(
        _check("pure_sine_peak_fallback", sine_peak["passed"], sine_peak)
    )

    try:
        if config.demo_adjustment is not None:
            adjustment = Adjustment(
                voice_id=config.demo_adjustment.voice_id,
                bars=config.demo_adjustment.bars,
                target_db=config.demo_adjustment.target_db,
                gain_delta_db=config.demo_adjustment.gain_delta_db,
            )
        else:
            voice_id = config.voice_ids[0]
            bar_index = config.bar_indices[0]
            adjustment = Adjustment(
                voice_id=voice_id,
                bars=[bar_index],
                target_db=config.target_for(bar_index, voice_id) + 2.0,
            )
        incremental = run_incremental(
            full,
            adjustment,
            output_dir,
            save_snapshot=False,
            write_outputs=False,
        )
        checks.append(
            _check(
                "incremental_matches_full_samplewise",
                bool(incremental["comparison"]["all_identical"]),
                incremental["comparison"],
            )
        )
    except Exception as exc:  # pragma: no cover - diagnostic path
        checks.append(
            _check(
                "incremental_matches_full_samplewise",
                False,
                {"error": str(exc)},
            )
        )

    report = {
        "passed": all(check["passed"] for check in checks),
        "checks": checks,
        "summary": {
            "total": len(checks),
            "passed": sum(1 for check in checks if check["passed"]),
            "failed": sum(1 for check in checks if not check["passed"]),
        },
        "config_fingerprint": config.fingerprint(),
        "output_dir": str(output_dir),
    }
    if write_report:
        dump_json(output_dir / "verify" / "acceptance.json", report)
    return report
