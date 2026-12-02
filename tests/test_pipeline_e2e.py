from __future__ import annotations

import numpy as np
from PIL import Image

from buoy_diag.generator import generate_batch
from buoy_diag.pipeline import process_batch


def test_generated_batch_runs_end_to_end_and_keeps_lost_frames(tmp_path):
    dataset_dir = tmp_path / "data" / "e2e"
    generate_batch(
        dataset_dir,
        seed=2026,
        scenario="stable",
        frames=6,
        buoy_id="E2E-BUOY",
        batch_id="E2E-01",
    )
    result_dir = tmp_path / "results" / "E2E-01"
    result = process_batch(
        dataset_dir,
        output_dir=result_dir,
        db_path=tmp_path / "e2e.sqlite3",
        persist=True,
    )

    assert result["status"] == "ok"
    assert result["frame_count"] == 6
    assert len(result["frames"]) == 6
    assert result["geometry"]["control_point_validation"]["pass"] is True
    assert result["geometry"]["pixel_reproducible"] is True
    assert result["tracking"]["previous_frame_substitution_used"] is False
    assert result["tracking"]["lost_count"] >= 1
    assert all(record["tracking_status"] == "lost" or record["pose"] is not None for record in result["frames"])
    assert any(record["tracking_status"] == "lost" for record in result["frames"])
    assert result["pose_statistics"]["pass"] is True
    assert result["trend_analysis"]["overall"]["label"] in {"stable", "oscillating", "tilting", "insufficient"}

    for index in range(6):
        corrected_path = result_dir / f"corrected/frame_{index:04d}.png"
        residual_path = result_dir / f"residual/frame_{index:04d}.npy"
        assert corrected_path.exists()
        with Image.open(corrected_path) as image:
            assert image.size == (640, 480)
        residual = np.load(residual_path, allow_pickle=False)
        assert residual.shape == (480, 640)
        assert residual.dtype == np.float32
    assert result["persistence"]["has_previous"] is False
