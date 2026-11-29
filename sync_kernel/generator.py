"""Deterministic sample-project and console-telemetry generator."""

from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
import random
from typing import Any

from .timecode import Rate, parse_timecode, resolve_rate, timecode_from_seconds


DEFAULT_SEED = 20261130


DEVICE_SPECS: list[dict[str, Any]] = [
    {
        "device_id": "lx-a",
        "name": "Lighting Console A",
        "category": "lighting",
        "vendor": "LumenWorks",
        "timecode_format": "25",
        "input_interface": "LTC",
        "lock_timeout_ms": 420,
        "holdover": {
            "policy": "freewheel",
            "internal_format": "30",
            "max_holdover_ms": 4000,
            "drift_ppm": 25000,
        },
        "compensation_ms": 0,
        "degradation": {"group": "lighting", "priority": 10},
        "sample_drift_scale": 1.0,
        "sample_reports_locked_when_lost": False,
    },
    {
        "device_id": "lx-b",
        "name": "Lighting Console B",
        "category": "lighting",
        "vendor": "Beamline",
        "timecode_format": "25",
        "input_interface": "artnet",
        "lock_timeout_ms": 1200,
        "holdover": {
            "policy": "freewheel",
            "internal_format": "30",
            "max_holdover_ms": 5000,
            "drift_ppm": 60000,
        },
        "compensation_ms": 0,
        "degradation": {"group": "lighting", "priority": 20},
        "sample_drift_scale": 1.0,
        "sample_reports_locked_when_lost": False,
    },
    {
        "device_id": "snd-a",
        "name": "Audio Console A",
        "category": "audio",
        "vendor": "WaveGrid",
        "timecode_format": "30",
        "input_interface": "MTC",
        "lock_timeout_ms": 500,
        "holdover": {
            "policy": "freewheel",
            "internal_format": "30",
            "max_holdover_ms": 4000,
            "drift_ppm": -4000,
        },
        "compensation_ms": 0,
        "degradation": {"group": "audio", "priority": 10},
        "sample_drift_scale": 1.0,
        "sample_reports_locked_when_lost": False,
    },
    {
        "device_id": "snd-b",
        "name": "Audio Console B",
        "category": "audio",
        "vendor": "WaveGrid",
        "timecode_format": "29.97ndf",
        "input_interface": "ltc",
        "lock_timeout_ms": 700,
        "holdover": {
            "policy": "none",
            "internal_format": "29.97ndf",
            "drift_ppm": 0,
        },
        "compensation_ms": 0,
        "degradation": {"group": "audio", "priority": 20},
        "sample_drift_scale": 0.0,
        "sample_reports_locked_when_lost": False,
    },
    {
        "device_id": "vid-a",
        "name": "Video Server A",
        "category": "video",
        "vendor": "FrameForge",
        "timecode_format": "29.97df",
        "input_interface": "SDI",
        "lock_timeout_ms": 300,
        "holdover": {
            "policy": "none",
            "internal_format": "29.97df",
            "drift_ppm": 0,
        },
        "compensation_ms": 0,
        "degradation": {"group": "video", "priority": 10},
        "sample_drift_scale": 0.0,
        "sample_reports_locked_when_lost": False,
    },
    {
        "device_id": "vid-b",
        "name": "Video Server B",
        "category": "video",
        "vendor": "FrameForge",
        "timecode_format": "29.97df",
        "input_interface": "sdi",
        "lock_timeout_ms": 900,
        "holdover": {
            "policy": "freewheel",
            "internal_format": "30",
            "max_holdover_ms": 5000,
            "drift_ppm": 30000,
        },
        "compensation_ms": 0,
        "degradation": {"group": "video", "priority": 20},
        "sample_drift_scale": 1.0,
        "sample_reports_locked_when_lost": False,
    },
    {
        "device_id": "rig-a",
        "name": "Stage Machinery A",
        "category": "mechanical",
        "vendor": "Kinetiq",
        "timecode_format": "24",
        "input_interface": "OSC",
        "lock_timeout_ms": 450,
        "holdover": {
            "policy": "freewheel",
            "internal_format": "24",
            "max_holdover_ms": 3000,
            "drift_ppm": 90000,
        },
        "compensation_ms": 0,
        "degradation": {"group": "rigging", "priority": 10},
        "sample_drift_scale": 1.0,
        "sample_reports_locked_when_lost": True,
    },
    {
        "device_id": "rig-b",
        "name": "Stage Machinery B",
        "category": "mechanical",
        "vendor": "Kinetiq",
        "timecode_format": "30",
        "input_interface": "LTC",
        "lock_timeout_ms": 1000,
        "holdover": {
            "policy": "freewheel",
            "internal_format": "30",
            "max_holdover_ms": 5000,
            "drift_ppm": 8000,
        },
        "compensation_ms": 0,
        "degradation": {"group": "rigging", "priority": 20},
        "sample_drift_scale": 1.0,
        "sample_reports_locked_when_lost": False,
    },
    {
        "device_id": "legacy-video",
        "name": "Legacy Video Console",
        "category": "video",
        "vendor": "RetroVision",
        "timecode_format": "vendor-x-48",
        "input_interface": "sdi",
        "lock_timeout_ms": 500,
        "holdover": {"policy": "none"},
        "compensation_ms": 0,
        "degradation": {"group": "video", "priority": 30},
    },
    {
        "device_id": "unconfigured-audio",
        "name": "Unconfigured Audio Console",
        "category": "audio",
        "vendor": "Unknown",
        "timecode_format": "30",
        "input_interface": "ltc",
        "holdover": {"policy": "none"},
        "compensation_ms": 0,
        "degradation": {"group": "audio", "priority": 30},
    },
]


EVENT_SPECS = [
    {
        "event_id": "E01",
        "name": "Pre-show preset",
        "at_timecode": "00:00:03:00",
        "window_id": "W1",
        "tolerance_ms": 35,
    },
    {
        "event_id": "E02",
        "name": "House to half",
        "at_timecode": "00:00:05:12",
        "window_id": "W2",
        "tolerance_ms": 40,
    },
    {
        "event_id": "E03",
        "name": "Holdover cue",
        "at_timecode": "00:00:06:05",
        "window_id": "W2",
        "tolerance_ms": 35,
    },
    {
        "event_id": "E04",
        "name": "Main vocal",
        "at_timecode": "00:00:09:00",
        "window_id": "W3",
        "tolerance_ms": 30,
    },
    {
        "event_id": "E05",
        "name": "Post-jump transition",
        "at_timecode": "00:00:12:06",
        "window_id": "W4",
        "tolerance_ms": 40,
    },
    {
        "event_id": "E06",
        "name": "Source switch follow",
        "at_timecode": "00:00:15:20",
        "window_id": "W4",
        "tolerance_ms": 40,
    },
    {
        "event_id": "E07",
        "name": "Finale",
        "at_timecode": "00:00:18:00",
        "window_id": "W5",
        "tolerance_ms": 40,
    },
]


def _event_offsets() -> dict[tuple[str, str], float]:
    # Hand-authored anomalies make the acceptance values easy to audit.  The
    # seeded jitter below is applied only where no explicit value is present.
    return {
        ("E03", "lx-b"): 68.0,
        ("E03", "snd-a"): -22.0,
        ("E03", "vid-b"): 74.0,
        ("E03", "rig-a"): 110.0,
        ("E03", "rig-b"): 16.0,
        ("E04", "vid-b"): 220.0,
        ("E05", "lx-b"): 185.0,
        ("E05", "rig-a"): 63.0,
        ("E06", "vid-b"): 88.0,
        ("E06", "lx-a"): 55.0,
    }


MISSING_TRIGGERS = {
    ("E03", "lx-a"),
    ("E03", "snd-b"),
    ("E03", "vid-a"),
}


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _project(seed: int) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "project_id": f"theatre-sync-{seed}",
        "seed": seed,
        "description": (
            "Deterministic theatre timecode interoperability fixture covering "
            "25-to-30 conversion, holdover, late timeout, jump and source switch."
        ),
        "master": {
            "generator_id": "master-tc-01",
            "format": "25",
            "start_timecode": "00:00:00:00",
            "frame_interval_ms": 40,
            "timeline_start_ms": 0,
            "timeline_end_ms": 20000,
            "stream": [],
            "anomalies": [
                {
                    "anomaly_id": "loss-800ms",
                    "kind": "timecode_loss",
                    "logical_time_ms": 5760,
                    "duration_ms": 800,
                    "last_timecode": "00:00:05:19",
                    "resume_timecode": "00:00:06:15",
                    "source_from": "master-a",
                    "source_to": "master-a",
                },
                {
                    "anomaly_id": "jump-10f",
                    "kind": "timecode_jump",
                    "logical_time_ms": 12000,
                    "jump_frames": 10,
                    "last_timecode": "00:00:11:24",
                    "resume_timecode": "00:00:12:10",
                    "source_from": "master-a",
                    "source_to": "master-a",
                },
                {
                    "anomaly_id": "switch-to-b",
                    "kind": "source_switch",
                    "logical_time_ms": 15520,
                    "source_from": "master-a",
                    "source_to": "master-b",
                    "last_timecode": "00:00:15:12",
                    "resume_timecode": "00:00:15:13",
                },
            ],
        },
        "devices": DEVICE_SPECS,
        "degradation_groups": [
            {
                "group_id": "lighting",
                "strategy": "priority_failover",
                "devices": ["lx-a", "lx-b"],
                "switch_on": ["loss", "jump", "source_switch"],
                "switch_delay_ms": 0,
                "continuation": "last_valid_plus_elapsed",
                "holdover_ms": 2000,
            },
            {
                "group_id": "audio",
                "strategy": "priority_failover",
                "devices": ["snd-a", "snd-b"],
                "switch_on": ["loss", "jump", "source_switch"],
                "switch_delay_ms": 0,
                "continuation": "last_valid_plus_elapsed",
                "holdover_ms": 2000,
            },
            {
                "group_id": "video",
                "strategy": "priority_failover",
                "devices": ["vid-a", "vid-b"],
                "switch_on": ["loss", "jump", "source_switch"],
                "switch_delay_ms": 0,
                "continuation": "last_valid_plus_elapsed",
                "holdover_ms": 2000,
            },
            {
                "group_id": "rigging",
                "strategy": "priority_failover",
                "devices": ["rig-a", "rig-b"],
                "switch_on": ["loss", "jump", "source_switch"],
                "switch_delay_ms": 0,
                "continuation": "last_valid_plus_elapsed",
                "holdover_ms": 2000,
            },
        ],
        "windows": [
            {
                "window_id": "W1",
                "name": "Preset",
                "start_ms": 0,
                "end_ms": 4000,
                "depends_on": [],
            },
            {
                "window_id": "W2",
                "name": "House and holdover",
                "start_ms": 4000,
                "end_ms": 7500,
                "depends_on": [],
            },
            {
                "window_id": "W3",
                "name": "Main vocal",
                "start_ms": 7500,
                "end_ms": 11000,
                "depends_on": ["W2"],
            },
            {
                "window_id": "W4",
                "name": "Jump and source switch",
                "start_ms": 11000,
                "end_ms": 17000,
                "depends_on": ["W3"],
            },
            {
                "window_id": "W5",
                "name": "Finale",
                "start_ms": 17000,
                "end_ms": 20500,
                "depends_on": ["W4"],
            },
        ],
        "events": EVENT_SPECS,
    }


def _master_stream(master_rate: Rate) -> list[dict[str, Any]]:
    stream: list[dict[str, Any]] = []
    for index, logical_ms in enumerate(range(0, 20001, 40)):
        if 5800 <= logical_ms < 6600:
            continue
        parsed = timecode_from_seconds(Fraction(logical_ms, 1000), master_rate)
        stream.append(
            {
                "seq": index,
                "logical_time_ms": logical_ms,
                "timecode": parsed.text,
                "format": master_rate.marker,
                "source_id": "master-a" if logical_ms < 15520 else "master-b",
            }
        )
    return stream


def _latest_master_frame_at(
    stream: list[dict[str, Any]], logical_ms: int, max_age_ms: int = 200
) -> dict[str, Any] | None:
    candidate: dict[str, Any] | None = None
    for frame in stream:
        if frame["logical_time_ms"] > logical_ms:
            break
        candidate = frame
    if candidate is None:
        return None
    if logical_ms - candidate["logical_time_ms"] > max_age_ms:
        return None
    return candidate


def _telemetry(
    project: dict[str, Any], seed: int
) -> dict[str, Any]:
    rng = random.Random(seed)
    master_rate, _ = resolve_rate(project["master"]["format"])
    stream = project["master"]["stream"]
    reports: list[dict[str, Any]] = []
    triggers: list[dict[str, Any]] = []
    device_specs = project["devices"]
    internal_states: dict[str, dict[str, Any]] = {}
    for device_index, spec in enumerate(device_specs):
        if device_index >= 8:
            continue
        internal_rate, _ = resolve_rate(spec["holdover"]["internal_format"])
        internal_states[spec["device_id"]] = {
            "last_rx_report_ms": None,
            "last_rx_seconds": Fraction(0),
            "last_source": "master-a",
            "last_internal_seconds": Fraction(0),
        }

    event_times = sorted(
        {
            int(round(float(parse_timecode(event["at_timecode"], master_rate).elapsed_ms)))
            for event in project["events"]
        }
    )
    report_times = sorted(set(range(0, 20001, 250)) | set(event_times))
    report_seq = 1000
    for logical_ms in report_times:
        for device_index, spec in enumerate(device_specs):
            if device_index >= 8:
                continue
            device_id = spec["device_id"]
            rate, _ = resolve_rate(spec["timecode_format"])
            internal_rate, _ = resolve_rate(spec["holdover"]["internal_format"])
            timeout = int(spec["lock_timeout_ms"])
            holdover = spec["holdover"]["policy"] == "freewheel"
            drift_ppm = float(spec["holdover"].get("drift_ppm", 0.0))
            frame = _latest_master_frame_at(stream, logical_ms)
            state = internal_states[device_id]
            received_tc: str | None = None
            source_id = state["last_source"]
            if frame is not None:
                received_tc = frame["timecode"]
                source_id = frame["source_id"]
                state["last_rx_report_ms"] = logical_ms
                state["last_rx_seconds"] = parse_timecode(received_tc, rate).elapsed_seconds
                state["last_source"] = source_id
                state["last_internal_seconds"] = Fraction(logical_ms, 1000)
                reported_lock = "locked"
            else:
                elapsed_since_rx = (
                    logical_ms - state["last_rx_report_ms"]
                    if state["last_rx_report_ms"] is not None
                    else 10**9
                )
                if not holdover:
                    reported_lock = "unlocked"
                elif elapsed_since_rx <= timeout:
                    reported_lock = "locked"
                else:
                    reported_lock = "unlocked"
                if spec.get("sample_reports_locked_when_lost") and holdover:
                    reported_lock = "locked"
            expected_elapsed = Fraction(logical_ms, 1000)
            if frame is not None or not holdover:
                internal_elapsed = state["last_rx_seconds"]
                if frame is not None:
                    internal_elapsed = expected_elapsed
            else:
                holdover_ms = max(
                    0, logical_ms - (state["last_rx_report_ms"] or logical_ms)
                )
                drift_ms = holdover_ms * drift_ppm / 1_000_000
                internal_elapsed = expected_elapsed + Fraction(str(drift_ms)) / 1000
            internal_tc = timecode_from_seconds(internal_elapsed, internal_rate)
            reports.append(
                {
                    "seq": report_seq,
                    "device_id": device_id,
                    "logical_time_ms": logical_ms,
                    "heartbeat": True,
                    "reported_lock": reported_lock,
                    "received_timecode": received_tc,
                    "received_format": rate.marker,
                    "internal_timecode": internal_tc.text,
                    "internal_format": internal_rate.marker,
                    "source_id": source_id,
                }
            )
            report_seq += 1

    explicit_offsets = _event_offsets()
    trigger_seq = 50000
    for event in project["events"]:
        event_ms = parse_timecode(event["at_timecode"], master_rate).elapsed_ms
        for device_index, spec in enumerate(device_specs):
            if device_index >= 8:
                continue
            device_id = spec["device_id"]
            if (event["event_id"], device_id) in MISSING_TRIGGERS:
                continue
            offset = explicit_offsets.get((event["event_id"], device_id))
            if offset is None:
                offset = round(rng.uniform(-9.0, 9.0), 3)
            actual_ms = round(float(event_ms) + offset, 3)
            internal_rate, _ = resolve_rate(spec["holdover"]["internal_format"])
            fired_tc = timecode_from_seconds(
                Fraction(str(actual_ms)) / 1000, internal_rate
            )
            triggers.append(
                {
                    "seq": trigger_seq,
                    "device_id": device_id,
                    "event_id": event["event_id"],
                    "fired_at_ms": actual_ms,
                    "fired_timecode": fired_tc.text,
                    "fired_format": internal_rate.marker,
                    "source_id": "master-b"
                    if actual_ms >= 15520
                    else "master-a",
                }
            )
            trigger_seq += 1
    return {
        "schema_version": 1,
        "project_id": project["project_id"],
        "reports": reports,
        "triggers": triggers,
    }


def _patch_sequence() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "project_id": f"theatre-sync-{DEFAULT_SEED}",
        "patches": [
            {
                "patch_id": "programme-rev2",
                "revision": 2,
                "operations": [
                    {
                        "op": "update_event",
                        "event_id": "E04",
                        "fields": {"tolerance_ms": 60},
                    },
                    {
                        "op": "set_event_compensation",
                        "event_id": "E03",
                        "device_id": "lx-b",
                        "value_ms": 20,
                    },
                ],
            },
            {
                "patch_id": "programme-rev3",
                "revision": 3,
                "operations": [
                    {
                        "op": "update_event",
                        "event_id": "E06",
                        "fields": {
                            "at_timecode": "00:00:15:21",
                            "tolerance_ms": 45,
                        },
                    }
                ],
            },
        ],
    }


def generate_sample(output_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    """Generate deterministic project, telemetry and patch-sequence JSON files."""

    output = Path(output_dir)
    project = _project(seed)
    master_rate, _ = resolve_rate(project["master"]["format"])
    project["master"]["stream"] = _master_stream(master_rate)
    telemetry = _telemetry(project, seed)
    patches = _patch_sequence()
    patches["project_id"] = project["project_id"]
    files = {
        "project": output / "project.json",
        "telemetry": output / "telemetry.json",
        "patches": output / "patch-sequence.json",
    }
    _write_json(files["project"], project)
    _write_json(files["telemetry"], telemetry)
    _write_json(files["patches"], patches)
    return files


def load_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value
