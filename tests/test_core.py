"""Standalone core tests (run: python3 tests/test_core.py or pytest)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gsb_audio.config import DEFAULT_PARAMS, RenderConfig
from gsb_audio.geometry import bearings_in_head_frame, wrap_deg
from gsb_audio.mesh import generate_seed_mesh, mesh_features
from gsb_audio.panning import vbap_pair_gains


def test_cardinal_bearings() -> None:
    head = np.array([[0.0, 0.0, 1.6]])
    az, el, _ = bearings_in_head_frame(
        head, np.array([0.0]), np.array([0.0]), np.array([[10.0, 0.0, 1.6]])
    )
    assert abs(az[0, 0]) < 1e-9 and abs(el[0, 0]) < 1e-9
    az, _, _ = bearings_in_head_frame(
        head, np.array([0.0]), np.array([0.0]), np.array([[0.0, -5.0, 1.6]])
    )
    assert abs(az[0, 0] - 90.0) < 1e-9  # world -Y is head right at yaw 0
    az, _, _ = bearings_in_head_frame(
        head, np.array([90.0]), np.array([0.0]), np.array([[0.0, 8.0, 1.6]])
    )
    assert abs(az[0, 0]) < 1e-9  # yaw 90 -> +Y is straight ahead


def test_vbap_energy_and_localization() -> None:
    cfg = RenderConfig.from_params(DEFAULT_PARAMS)
    gains = vbap_pair_gains(np.array([0.0, 30.0, 60.0, 200.0, 350.0]), cfg.speaker_azimuth_deg)
    energy = (gains**2).sum(axis=-1)
    assert np.allclose(energy, 1.0, atol=1e-12)
    assert int(np.argmax(gains[2])) == 1  # 60 deg -> speaker at 60
    assert abs(gains[1, 0] - gains[1, 1]) < 1e-12  # 30 deg midpoint pair
    assert gains.shape[-1] >= 4


def test_wrap() -> None:
    assert abs(wrap_deg(181.0) - (-179.0)) < 1e-12
    assert abs(wrap_deg(-181.0) - 179.0) < 1e-12


def test_mesh_volume_positive_and_closed() -> None:
    rng = np.random.default_rng(123)
    mesh = generate_seed_mesh(8.0, 7.0, 6.0, rng, name="t")
    features = mesh_features(mesh)
    assert features["volume_mm3"] > 100.0
    assert mesh.faces.max() < mesh.vertices.shape[0]


def _run_all() -> int:
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {exc}")
    print(f"\n{ 'ALL PASS' if failures == 0 else str(failures) + ' FAILED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(_run_all())
