import json

import numpy as np
import pytest
import soundfile as sf

from ritual_binaural import OCTAVE_BANDS_HZ, ROOM_SCHEMA
from ritual_binaural.errors import BusinessError
from ritual_binaural.pipeline import run_full_render, run_incremental_update
from ritual_binaural.schema import Event, apply_material_override, room_from_dict
from ritual_binaural.snapshot import read_snapshot, validate_snapshot_against_room


def _build_world(tmp_path, *, window_ms=60.0, shared_material=True):
    sr = 8000
    tracks = tmp_path / "tracks"
    tracks.mkdir()
    rng = np.random.default_rng(0)
    for name, freq in (("s1.wav", 220.0), ("s2.wav", 330.0)):
        t = np.arange(int(0.9 * sr)) / sr
        audio = 0.5 * np.sin(2 * np.pi * freq * t) * np.exp(-t / 0.4) + 0.05 * rng.standard_normal(t.size)
        sf.write(str(tracks / name), audio.astype(np.float32), sr, subtype="FLOAT")

    if shared_material:
        materials = {"m": {"version": "v1", "absorption": {str(b): 0.12 for b in OCTAVE_BANDS_HZ}}}
        surfaces = {k: {"material_id": "m"} for k in
                     ("x_minus", "x_plus", "y_minus", "y_plus", "z_minus", "z_plus")}
    else:
        surface_keys = ("x_minus", "x_plus", "y_minus", "y_plus", "z_minus", "z_plus")
        materials = {f"m_{k}": {"version": "v1", "absorption": {str(b): 0.12 for b in OCTAVE_BANDS_HZ}}
                     for k in surface_keys}
        surfaces = {k: {"material_id": f"m_{k}"} for k in surface_keys}

    doc = {
        "schema": ROOM_SCHEMA, "seed": 11, "sample_rate": sr,
        "dimensions_cm": {"x": 400, "y": 300, "z": 200},
        "surfaces": surfaces, "materials": materials,
        "listener": {"position_cm": [200, 120, 80], "facing_deg": 0.0, "head_radius_cm": 9.0},
        "sources": [
            {"id": "s1", "track": "s1.wav", "position_cm": [90, 220, 70], "gain": 1.0},
            {"id": "s2", "track": "s2.wav", "position_cm": [310, 210, 90], "gain": 1.0},
        ],
        "render": {"early_window_ms": window_ms, "segment_count": 8},
    }
    room = room_from_dict(doc)
    events = [
        Event(event_id="e1", source_id="s1", track="s1.wav", start_s=0.0, gain=1.0, label=""),
        Event(event_id="e2", source_id="s2", track="s2.wav", start_s=0.15, gain=0.9, label=""),
    ]
    return room, events, tracks


def _read(path):
    audio, sr = sf.read(str(path), dtype="float64", always_2d=True)
    return audio, sr


def test_full_render_deterministic_and_snapshot(tmp_path):
    room, events, tracks = _build_world(tmp_path)
    out1 = tmp_path / "run1"
    rep1 = run_full_render(room, events, tracks, out1)
    out2 = tmp_path / "run2"
    run_full_render(room, events, tracks, out2)
    a, _ = _read(out1 / "binaural_render.wav")
    b, _ = _read(out2 / "binaural_render.wav")
    assert a.shape == b.shape and np.array_equal(a, b)
    assert (out1 / "binaural_render.wav").is_file()
    snap = read_snapshot(out1 / "snapshots" / "snapshot_v1.json")
    checks = validate_snapshot_against_room(snap, room)
    assert checks["fingerprint_match"]
    tampered = dict(snap)
    tampered["room_fingerprint"] = "fp_bad"
    with pytest.raises(BusinessError) as ei:
        validate_snapshot_against_room(tampered, room)
    assert ei.value.code == "E_SNAPSHOT_FINGERPRINT_MISMATCH"
    assert rep1["global_metrics"]["binaural_channel_correlation"] is not None


def test_incremental_all_affected_matches_full_recompute(tmp_path):
    room, events, tracks = _build_world(tmp_path)
    v1 = tmp_path / "v1"
    run_full_render(room, events, tracks, v1)

    override = tmp_path / "ov.json"
    override.write_text(json.dumps({
        "surfaces": {"z_plus": {"absorption": {"1000": 0.55, "2000": 0.6}}}
    }), encoding="utf-8")
    edited, info = apply_material_override(room, override)
    inc = tmp_path / "inc"
    rep = run_incremental_update(edited, info, events, tracks, v1, inc)
    full_v2 = tmp_path / "full_v2"
    run_full_render(edited, events, tracks, full_v2)

    decisions = {d["source_id"]: d["status"] for d in rep["incremental"]["decisions"]}
    # 共享材质被修改后所有面依赖该材质 -> 所有声源重算。
    assert set(decisions.values()) == {"recomputed"}
    inc_mix, _ = _read(inc / "binaural_render.wav")
    full_mix, _ = _read(full_v2 / "binaural_render.wav")
    assert inc_mix.shape == full_mix.shape
    assert np.array_equal(inc_mix, full_mix)
    for sid in ("s1", "s2"):
        a, _ = _read(inc / "sources" / f"{sid}.wav")
        b, _ = _read(full_v2 / "sources" / f"{sid}.wav")
        assert np.array_equal(a, b)
    snap = read_snapshot(inc / "snapshots" / "snapshot_v2.json")
    assert snap["snapshot_seq"] == 2
    with pytest.raises(BusinessError):
        validate_snapshot_against_room(snap, room)


def test_incremental_reuses_unaffected_source(tmp_path):
    # 独立材质 + 极短早期窗：构造一个被修改面与某声源无窗内路径的情形，
    # 无论分区如何，逐决策核对“重算==全量、复用==上一版”的不变量。
    room, events, tracks = _build_world(tmp_path, window_ms=5.0, shared_material=False)
    v1 = tmp_path / "v1"
    run_full_render(room, events, tracks, v1)

    override = tmp_path / "ov.json"
    override.write_text(json.dumps({
        "surfaces": {"x_plus": {"absorption": {"1000": 0.6}}}
    }), encoding="utf-8")
    edited, info = apply_material_override(room, override)
    inc = tmp_path / "inc"
    rep = run_incremental_update(edited, info, events, tracks, v1, inc)
    full_v2 = tmp_path / "full_v2"
    run_full_render(edited, events, tracks, full_v2)

    statuses = {d["source_id"]: d["status"] for d in rep["incremental"]["decisions"]}
    assert "reused" in statuses.values() and "recomputed" in statuses.values(), statuses
    for d in rep["incremental"]["decisions"]:
        sid = d["source_id"]
        inc_wav, _ = _read(inc / "sources" / f"{sid}.wav")
        if d["status"] == "recomputed":
            ref_wav, _ = _read(full_v2 / "sources" / f"{sid}.wav")
            assert np.array_equal(inc_wav, ref_wav), sid
        else:
            old_wav, _ = _read(v1 / "sources" / f"{sid}.wav")
            assert np.array_equal(inc_wav, old_wav), sid
            assert d["samples_unchanged"] is True
