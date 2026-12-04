import math

import numpy as np

from ritual_binaural import OCTAVE_BANDS_HZ, ROOM_SCHEMA
from ritual_binaural.geometry import (
    bearing_angles,
    enumerate_reflections,
    enumerate_sequences_for_point,
    mirror_coordinate,
    window_order_cap,
)
from ritual_binaural.schema import room_from_dict


def _room(window_ms=80.0, dims=(1000, 800, 400), listener=(500, 400, 120),
           source=(500, 400, 100), material_alpha=0.1):
    doc = {
        "schema": ROOM_SCHEMA,
        "seed": 7,
        "sample_rate": 48000,
        "dimensions_cm": {"x": dims[0], "y": dims[1], "z": dims[2]},
        "surfaces": {k: {"material_id": "m"} for k in
                     ("x_minus", "x_plus", "y_minus", "y_plus", "z_minus", "z_plus")},
        "materials": {"m": {"version": "v1", "absorption": {str(b): material_alpha for b in OCTAVE_BANDS_HZ}}},
        "listener": {"position_cm": list(listener), "facing_deg": 0.0, "head_radius_cm": 9.0},
        "sources": [{"id": "s", "track": "s.wav", "position_cm": list(source)}],
        "render": {"early_window_ms": window_ms},
    }
    return room_from_dict(doc)


def test_first_order_mirror_coordinates_and_cardinal_directions():
    room = _room()
    refs = enumerate_reflections(room, room.sources[0])
    order1 = {r.sequence_surfaces[0]: r for r in refs if r.order == 1}
    assert set(order1) == {"x_minus", "x_plus", "y_minus", "y_plus", "z_minus", "z_plus"}
    assert order1["x_minus"].image_cm == (-500, 400, 100)
    assert order1["x_plus"].image_cm == (1500, 400, 100)
    assert order1["y_minus"].image_cm == (500, -400, 100)
    assert order1["y_plus"].image_cm == (500, 1200, 100)
    assert order1["z_minus"].image_cm == (500, 400, -100)
    assert order1["z_plus"].image_cm == (500, 400, 700)
    assert abs(order1["x_minus"].az_deg - (-90.0)) < 1e-9
    assert abs(order1["x_plus"].az_deg - 90.0) < 1e-9
    assert abs(order1["z_minus"].el_deg - (-90.0)) < 1e-9
    assert abs(order1["z_plus"].el_deg - 90.0) < 1e-9
    assert abs(order1["y_plus"].az_deg) < 1e-9
    assert abs(abs(order1["y_minus"].az_deg) - 180.0) < 1e-9


def test_arrival_time_matches_independent_formula():
    room = _room()
    r = next(r for r in enumerate_reflections(room, room.sources[0])
             if r.order == 1 and r.sequence_surfaces[0] == "x_minus")
    d_direct = 20.0
    d_image = math.hypot(1000.0, 20.0)
    expected_tau = (d_image - d_direct) / (343.0 * 100.0)
    assert abs(r.delay_s - expected_tau) < 1e-12
    assert abs(r.delay_samples_exact - expected_tau * 48000) < 1e-6
    assert r.tap_sample == round(expected_tau * 48000)
    # 幅度链：one_minus_alpha 模式下一阶反射幅度 = (D0/D)* (1-alpha)
    assert abs(r.absorption_product - 0.9) < 1e-12
    assert abs(r.amplitude_gain - (d_direct / d_image) * 0.9) < 1e-10


def test_mirror_coordinate_keeps_integer_cm():
    assert mirror_coordinate((123, 456, 78), "x_minus", (1000, 800, 400)) == (-123, 456, 78)
    assert mirror_coordinate((123, 456, 78), "x_plus", (1000, 800, 400)) == (1877, 456, 78)
    assert all(isinstance(v, int) for v in mirror_coordinate((1, 2, 3), "z_plus", (10, 20, 30)))


def test_lattice_matches_sequence_enumeration_order_one():
    room = _room()
    seq = enumerate_sequences_for_point(room.sources[0].position_cm, room.dims_cm, 1)
    seq_images = {img for img, seqv in seq if len(seqv) == 1}
    lattice = {r.image_cm for r in enumerate_reflections(room, room.sources[0]) if r.order == 1}
    assert seq_images == lattice


def test_window_truncates_paths_and_drives_order_cap():
    room = _room(window_ms=80)
    full = enumerate_reflections(room, room.sources[0])
    short = enumerate_reflections(room, room.sources[0], early_window_s=0.005)
    assert len(short) < len(full)
    assert all(r.delay_s <= 0.005 + 1e-9 for r in short if r.order > 0)
    cap = window_order_cap(room, 0.08)
    assert cap["order_cap_geometric_bound"] >= 1
    assert "formula" in cap


def test_azimuth_sign_follows_layout_for_facing_zero():
    room = _room(source=(300, 300, 100), listener=(500, 400, 120))
    az, _, _ = bearing_angles(np.asarray([300, 300, 100]),
                              np.asarray([500, 400, 120]), 0.0)
    assert az < 0  # 声源在听音点左侧（x 更小）
    room_r = _room(source=(700, 300, 100), listener=(500, 400, 120))
    az_r, _, _ = bearing_angles(np.asarray([700, 300, 100]),
                                np.asarray([500, 400, 120]), 0.0)
    assert az_r > 0
