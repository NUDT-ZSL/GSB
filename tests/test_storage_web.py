from __future__ import annotations

from buoy_diag.storage import BatchStore
from buoy_diag.web import create_app


def _minimal_result(batch_id: str, labels: list[str]) -> dict:
    frame_labels = []
    pose_series = []
    for index, label in enumerate(labels):
        frame_labels.append(
            {
                "frame": index,
                "window_start": max(0, index - 8),
                "window_end": index,
                "label": label,
                "label_zh": {"stable": "平稳", "tilting": "倾斜加剧", "oscillating": "振荡"}[label],
                "channels": {
                    "roll": {
                        "slope_deg_per_frame": 0.3 if label == "tilting" else 0.01,
                        "detrended_amplitude_deg": 1.5,
                    },
                    "pitch": {
                        "slope_deg_per_frame": 0.1 if label == "tilting" else 0.0,
                        "detrended_amplitude_deg": 0.6,
                    },
                },
                "evidence": [],
            }
        )
        pose_series.append(
            {
                "frame": index,
                "time_s": index / 2.0,
                "tracking_status": "tracked",
                "roll_deg": 1.0,
                "pitch_deg": 0.2,
                "yaw_deg": 180.0,
                "truth_pose": {"roll_deg": 1.0, "pitch_deg": 0.2, "yaw_deg": 180.0},
                "trend_label": label,
            }
        )
    frames = []
    for index, label in enumerate(labels):
        frames.append(
            {
                "frame": index,
                "time_s": index / 2.0,
                "tracking_status": "tracked",
                "tracking": {
                    "tracking_confidence": 0.9,
                    "reason_code": None,
                    "matched_count": 5,
                    "residual_px": 0.1,
                    "mask_evidence": {},
                    "visibility": {},
                    "features": [],
                    "line": {},
                },
                "pose": {"roll_deg": 1.0, "pitch_deg": 0.2, "yaw_deg": 180.0},
                "truth_pose": {"roll_deg": 1.0, "pitch_deg": 0.2, "yaw_deg": 180.0},
                "pose_error": None,
                "trend": frame_labels[index],
                "geometry": {
                    "corrected_path": f"corrected/frame_{index:04d}.png",
                    "overlay_path": f"overlays/frame_{index:04d}.png",
                    "mask_corrected_path": f"masks/frame_{index:04d}.png",
                    "residual_visual_path": f"residual/frame_{index:04d}_vis.png",
                    "residual_stats_px": {"max_px": 0.0},
                    "corrected_sha256": "0",
                    "control_point_max_error_px": 0.0,
                    "reproducibility": {},
                },
                "tracking_evaluation": None,
                "source_frame_path": f"/tmp/frame_{index}.png",
                "source_mask_path": f"/tmp/mask_{index}.png",
            }
        )
    return {
        "schema_version": 1,
        "status": "ok",
        "batch_id": batch_id,
        "buoy_id": "TEST",
        "scenario": "test",
        "seed": 1,
        "frame_count": len(labels),
        "fps": 2.0,
        "calibration": {"fx": 1, "fy": 1, "cx": 0, "cy": 0, "k1": 1, "k2": 0},
        "geometry": {
            "status": "ok",
            "pixel_reproducible": True,
            "control_point_validation": {"control_point_max_error_px": 0.0, "tolerance_px": 0.5, "pass": True},
        },
        "tracking": {"tracked_count": len(labels), "lost_count": 0, "frame_count": len(labels)},
        "pose_statistics": {"max_abs_error_deg": 0.1, "statistics": {}},
        "wrap_handling": {"event_count": 0, "events": []},
        "trend_analysis": {
            "overall": {"label": labels[-1], "label_zh": {"stable": "平稳", "tilting": "倾斜加剧", "oscillating": "振荡"}[labels[-1]], "evaluation_window": {}},
            "frame_labels": frame_labels,
            "participation": [{"frame": i, "trend_included": True, "interpolated": False, "alert_eligible": True} for i in range(len(labels))],
        },
        "alerts": {"alerts": [], "alert_count": 0, "alert_count_by_attribution": {"glare_interference": 0, "feature_loss": 0, "true_tilt": 0}},
        "pose_series": pose_series,
        "frames": frames,
        "acceptance": {},
    }


def test_storage_keeps_previous_batch_and_lists_trend_changes(tmp_path):
    database = tmp_path / "test.sqlite3"
    with BatchStore(database) as store:
        first = _minimal_result("B001", ["stable", "stable", "stable"])
        store.save(first)
        assert first["persistence"]["has_previous"] is False
        second = _minimal_result("B002", ["stable", "tilting", "tilting"])
        comparison = store.save(second)
        assert comparison["has_previous"] is True
        assert comparison["previous_batch_id"] == "B001"
        assert comparison["trend_changed_count"] == 2
        assert [item["frame"] for item in comparison["trend_changed_frames"]] == [1, 2]
        loaded = store.get_batch("B002")
        assert loaded is not None
        assert loaded["result"]["persistence"]["previous_batch_id"] == "B001"
        assert len(store.list_batches("TEST")) == 2


def test_flask_batch_api_serves_compact_dashboard_payload(tmp_path):
    database = tmp_path / "web.sqlite3"
    with BatchStore(database) as store:
        store.save(_minimal_result("WEB-01", ["stable", "tilting"]))
    app = create_app(db_path=database, results_root=tmp_path / "results", data_root=tmp_path / "data")
    client = app.test_client()
    assert client.get("/health").status_code == 200
    index = client.get("/")
    assert index.status_code == 200
    assert b"WEB-01" in index.data
    api = client.get("/api/batches/WEB-01")
    assert api.status_code == 200
    payload = api.get_json()
    assert payload["batch_id"] == "WEB-01"
    assert len(payload["pose_series"]) == 2
    assert client.get("/api/batches/WEB-01/frames/1").status_code == 200
    assert client.get("/api/batches/UNKNOWN").status_code == 404
