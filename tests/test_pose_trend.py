from __future__ import annotations

import math

import numpy as np

from buoy_diag.pose import angle_stats, angular_difference_deg, unwrap_sequence, wrap_deg
from buoy_diag.trend import analyze_trends


def _records(values, *, lost_frames=(), fps=2.0):
    records = []
    for index, (roll, pitch, yaw) in enumerate(values):
        tracked = index not in lost_frames
        records.append(
            {
                "frame": index,
                "time_s": index / fps,
                "tracking_status": "tracked" if tracked else "lost",
                "pose": (
                    {"roll_deg": roll, "pitch_deg": pitch, "yaw_deg": yaw}
                    if tracked
                    else None
                ),
            }
        )
    return records


def test_yaw_wrap_and_statistics_use_shortest_arc():
    assert float(wrap_deg(181.0)) == -179.0
    assert float(wrap_deg(-181.0)) == 179.0
    assert float(angular_difference_deg(-179.0, 179.0)) == 2.0
    stats = angle_stats([-179.0, 179.0])
    assert stats["mean_deg"] == 0.0
    assert stats["max_abs_deg"] == 179.0
    values = unwrap_sequence([178.0, 179.5, -179.0, -177.5])
    assert values == [178.0, 179.5, 181.0, 182.5]


def test_lost_frame_is_interpolated_for_trend_but_not_alert_eligible():
    values = [
        (1.0 + 0.1 * i, 0.4, 180.0) for i in range(12)
    ]
    records = _records(values, lost_frames={5})
    trend = analyze_trends(records, fps=2.0)
    participation = trend["participation"][5]
    assert participation["trend_included"] is True
    assert participation["interpolated"] is True
    assert participation["alert_eligible"] is False
    assert trend["series"]["roll_deg"][5] is not None
    assert records[5]["pose"] is None


def test_trend_classifies_stable_oscillating_and_tilting():
    n = 24
    t = np.arange(n) / 2.0
    stable = [
        (0.7 * math.sin(2 * math.pi * ti / 7.0), 0.4 * math.sin(2 * math.pi * ti / 6.0), 180.0)
        for ti in t
    ]
    oscillating = [
        (5.5 * math.sin(2 * math.pi * ti / 4.0), 2.2 * math.sin(2 * math.pi * ti / 6.0), 180.0)
        for ti in t
    ]
    tilting = [
        (2.0 + 9.0 * (i / (n - 1)) + 0.4 * math.sin(2 * math.pi * ti / 6.0), 1.0 + 4.5 * (i / (n - 1)), 180.0)
        for i, ti in enumerate(t)
    ]
    labels = {}
    for name, values in {"stable": stable, "oscillating": oscillating, "tilting": tilting}.items():
        result = analyze_trends(_records(values), fps=2.0)
        labels[name] = result["overall"]["label"]
    assert labels == {"stable": "stable", "oscillating": "oscillating", "tilting": "tilting"}
