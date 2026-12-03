"""Fast focused unit tests for the cave-survey toolkit."""

from __future__ import annotations

import os
import tempfile

import numpy as np
import pytest

from cave_survey.config import Config
from cave_survey.generator import generate_dataset
from cave_survey.raster import rasterize
from cave_survey.reference import exact_ao_for_probes
from cave_survey.storage import CommittedVersionError, StationOrderError, StationStore


def test_generator_is_deterministic():
    cfg = Config()
    first = generate_dataset(cfg)
    second = generate_dataset(cfg)
    assert np.array_equal(first.vertices, second.vertices)
    assert np.array_equal(first.faces, second.faces)
    assert np.array_equal(first.face_tags, second.face_tags)
    assert first.truth == second.truth
    assert len(first.cell_map) == len(second.cell_map)
    # Three required structures and two view types are present.
    kinds = {c.get("structure") for c in first.cell_map}
    assert {"recess", "rock", "branch"} <= kinds
    view_types = {c.view_type for c in first.cameras.values()}
    assert {"oblique", "closeup"} <= view_types


def test_analytic_truth_matches_exact_mesh_reference():
    ds = generate_dataset(Config())
    rows = exact_ao_for_probes(ds, samples=256)
    for row in rows:
        assert row["abs_diff_vs_analytic"] < 0.03, row


def test_empty_mesh_flags_all_pixels_uncovered():
    from cave_survey.geometry import Camera

    cam = Camera("empty", "T", "oblique", position=(0, 0, 1), target=(0, 1, 1),
                 hfov_deg=60, width=32, height=24)
    buf = rasterize(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64),
                    np.zeros(0, np.int8), cam, Config())
    assert not buf.valid.any()
    assert int((buf.degen & 1).sum()) == 32 * 24
    assert np.all(buf.normal == 0.0)


def test_needle_triangle_is_recorded():
    from cave_survey.geometry import Camera

    verts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0 + 1e-9, 1e-9, 0.0]])
    faces = np.array([[0, 1, 2]], dtype=np.int64)
    cam = Camera("needle", "T", "closeup", position=(0.5, -2.0, 0.5),
                 target=(0.5, 0.0, 0.0), hfov_deg=60, width=64, height=48)
    buf = rasterize(verts, faces, np.array([0], np.int8), cam, Config())
    assert len(buf.degenerate_triangles) >= 1


def test_storage_refuses_duplicate_and_disorder():
    with tempfile.TemporaryDirectory() as tmp:
        store = StationStore(os.path.join(tmp, "t.db"))
        maps = {
            "ao_raw": np.zeros((8, 8)), "ao_denoised": np.zeros((8, 8)),
            "noise_std": np.zeros((8, 8)), "contact": np.zeros((8, 8), bool),
            "boundary_label": np.zeros((8, 8), np.int32),
            "boundary_source": np.zeros((8, 8), np.uint8),
        }
        meta = {"session": "x"}
        store.commit_result(station_id="ST-01", view="v", seq=1, direction="+X",
                            section_orientation="z-up", splice_plane={"normal": [1, 0, 0]},
                            seed=1, maps=maps, meta=meta)
        with pytest.raises(CommittedVersionError) as exc:
            store.commit_result(station_id="ST-01", view="v", seq=1, direction="+X",
                                section_orientation="z-up", splice_plane={}, seed=1,
                                maps=maps, meta=meta)
        assert exc.value.code == "E_STATION_COMMITTED"
        with pytest.raises(StationOrderError) as exc:
            store.commit_result(station_id="ST-03", view="v", seq=3, direction="+X",
                                section_orientation="z-up", splice_plane={}, seed=1,
                                maps=maps, meta=meta)
        assert exc.value.code == "E_STATION_ORDER"
        assert store.db_fingerprint()["stations"] == 1
        store.commit_result(station_id="ST-02", view="v", seq=2, direction="+X",
                            section_orientation="z-up", splice_plane={"normal": [1, 0, 0]},
                            seed=1, maps=maps, meta=meta)
        chain = store.load_chain()
        assert [s["station_id"] for s in chain] == ["ST-01", "ST-02"]
        read = store.read_result("ST-01", "v")
        assert read["ao_raw"].shape == (8, 8)
        store.close()
