from __future__ import annotations

from buoy_diag.alerts import evaluate_alerts


def _record(index, *, confidence=0.9, body_glare=0.0, roll=11.0, status="tracked", missing=0):
    tracked = status == "tracked"
    return {
        "frame": index,
        "time_s": index / 2.0,
        "tracking_status": status,
        "tracking": {
            "status": status,
            "tracking_confidence": confidence if tracked else 0.0,
            "matched_count": 5 - missing if tracked else 0,
            "expected_feature_count": 5,
            "mask_evidence": {
                "body_roi_glare_fraction": body_glare,
                "marker_mask_coverage": [],
                "predicted_marker_mask_coverage": [],
            },
            "fog_visibility": 0.8,
        },
        "pose": {"roll_deg": roll, "pitch_deg": 0.5, "yaw_deg": 180.0} if tracked else None,
        "trend": {"label": "tilting"},
    }


def test_alert_attribution_has_glare_feature_loss_and_true_tilt():
    records = [_record(i) for i in range(9)]
    records[3] = _record(3, status="lost")
    records[4] = _record(4, confidence=0.5, missing=2)
    records[6] = _record(6, body_glare=0.28)
    result = evaluate_alerts(records)
    labels = {alert["attribution"]["label"] for alert in result["alerts"]}
    assert {"true_tilt", "glare_interference", "feature_loss"} <= labels
    for alert in result["alerts"]:
        evidence = alert["attribution"]["evidence"]
        assert "body_roi_glare_fraction" in evidence
        assert "tracking_confidence" in evidence
        assert "neighbor_pose_trend" in evidence
        assert alert["attribution"]["rule_id"]
        assert alert["attribution"]["checks"]
    assert any(item["frame"] == 3 for item in result["suppressed_by_tracking_loss"])
    assert all(alert["frame"] != 3 for alert in result["alerts"])


def test_yaw_threshold_uses_wrapped_reference_distance():
    records = [_record(i) for i in range(4)]
    for record in records:
        record["pose"]["yaw_deg"] = 179.0
        record["pose"]["roll_deg"] = 1.0
    result = evaluate_alerts(records)
    assert result["alert_count"] == 0
