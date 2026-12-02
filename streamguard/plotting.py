"""Timeline plot with watermark decisions, playback rate and double talk."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

from .config import MeetingConfig


def _mid_seconds(rows: list[dict[str, Any]]) -> list[float]:
    return [
        (float(row["start_ms"]) + float(row["end_ms"])) / 2000.0 for row in rows
    ]


def render_timeline(
    path: str | Path,
    scenario: dict[str, Any],
    config: MeetingConfig,
    result: dict[str, Any],
) -> None:
    decisions = result["slot_decisions"]
    ledger = result["latency_ledger"]
    rates = result["rate_curve"]
    x = _mid_seconds(decisions)
    speech_events = scenario["event_timeline"]["speech_events"]
    double_talk_events = scenario["event_timeline"]["double_talk_events"]

    fig, axes = plt.subplots(
        3,
        1,
        figsize=(16, 11),
        sharex=True,
        gridspec_kw={"height_ratios": [1.35, 1.0, 1.0]},
    )
    ax_water, ax_rate, ax_delay = axes

    for event in speech_events:
        start = float(event["start_ms"]) / 1000.0
        end = float(event["end_ms"]) / 1000.0
        for axis in axes:
            axis.axvspan(start, end, color="#5B8DB8", alpha=0.08, linewidth=0)
        ax_water.text(
            (start + end) / 2,
            0.97,
            event["id"],
            transform=ax_water.get_xaxis_transform(),
            ha="center",
            va="top",
            fontsize=7,
            color="#315E80",
            rotation=0,
        )

    for event in double_talk_events:
        start = float(event["start_ms"]) / 1000.0
        end = float(event["end_ms"]) / 1000.0
        for axis in axes:
            axis.axvspan(start, end, color="#E08A3C", alpha=0.16, linewidth=0)
        ax_water.text(
            (start + end) / 2,
            0.90,
            event["id"],
            transform=ax_water.get_xaxis_transform(),
            ha="center",
            va="top",
            fontsize=7,
            color="#9A4D00",
        )

    ax_water.step(
        x,
        [row["upper_buffer_ms"] for row in decisions],
        where="mid",
        color="#9E9E9E",
        linewidth=1.1,
        label="upper (latency budget)",
    )
    ax_water.step(
        x,
        [row["target_buffer_ms"] for row in decisions],
        where="mid",
        color="#1F77B4",
        linewidth=2.0,
        label="target watermark",
    )
    ax_water.step(
        x,
        [row["lower_buffer_ms"] for row in decisions],
        where="mid",
        color="#D62728",
        linewidth=1.7,
        label="lower watermark",
    )
    ax_water.step(
        x,
        [row["minimum_buffer_ms"] for row in decisions],
        where="mid",
        color="#8C564B",
        linewidth=1.2,
        linestyle="--",
        label="continuous-play minimum",
    )
    ax_water.plot(
        x,
        [row["min_water_ms"] for row in ledger],
        color="#2CA02C",
        linewidth=1.2,
        marker=".",
        markersize=2.5,
        label="observed minimum water",
    )
    ax_water.set_ylabel("Buffer (ms)")
    ax_water.set_ylim(bottom=0)
    ax_water.grid(alpha=0.22)
    ax_water.legend(loc="upper right", fontsize=8, ncol=2)
    ax_water.set_title(
        "Unified timeline: watermarks, catch-up rate and double-talk sync"
    )

    ax_rate.step(
        x,
        [row["rate"] for row in rates],
        where="mid",
        color="#FF7F0E",
        linewidth=2.0,
        label="planned playback rate",
    )
    ax_rate.step(
        x,
        [row["effective_rate"] for row in rates],
        where="mid",
        color="#9467BD",
        linewidth=1.2,
        label="effective rate (integer stepping)",
    )
    ax_rate.axhline(
        config.effective_max_rate,
        color="#C62828",
        linestyle=":",
        linewidth=1.2,
        label="rate cap",
    )
    ax_rate.axhline(1.0, color="#555555", linewidth=0.8)
    ax_rate.set_ylabel("Playback rate")
    ax_rate.set_ylim(0.985, max(1.06, config.effective_max_rate + 0.01))
    ax_rate.grid(alpha=0.22)
    ax_rate_pitch = ax_rate.twinx()
    ax_rate_pitch.step(
        x,
        [row["pitch_shift_cents"] for row in rates],
        where="mid",
        color="#17BECF",
        linewidth=1.0,
        alpha=0.8,
        label="pitch shift",
    )
    ax_rate_pitch.axhline(
        config.pitch_tolerance_cents,
        color="#17BECF",
        linestyle="--",
        linewidth=0.8,
    )
    ax_rate_pitch.set_ylabel("Pitch shift (cents)")
    lines, labels = ax_rate.get_legend_handles_labels()
    pitch_lines, pitch_labels = ax_rate_pitch.get_legend_handles_labels()
    ax_rate.legend(
        lines + pitch_lines,
        labels + pitch_labels,
        loc="upper right",
        fontsize=8,
        ncol=2,
    )

    ax_delay.plot(
        x,
        [row["end_delay_ms"] for row in ledger],
        color="#D62728",
        linewidth=1.7,
        label="cumulative playback delay",
    )
    ax_delay.step(
        x,
        [row["end_water_ms"] for row in ledger],
        where="mid",
        color="#2CA02C",
        linewidth=1.1,
        label="end-of-slot water",
    )
    underrun_styles = {
        "insufficient_buffer": ("o", "#1F77B4"),
        "catchup_rate_too_high": ("^", "#FF7F0E"),
        "packet_loss_exceeded": ("x", "#8B0000"),
    }
    for cause, (marker, color) in underrun_styles.items():
        points = [row for row in result["underruns"] if row["cause"] == cause]
        if points:
            ax_delay.scatter(
                [float(row["start_ms"]) / 1000.0 for row in points],
                [
                    next(
                        (
                            ledger[int(row["slot_index"])]["end_delay_ms"]
                            for _ in [0]
                        ),
                        0.0,
                    )
                    for row in points
                ],
                marker=marker,
                s=30,
                color=color,
                zorder=5,
                label=f"underrun: {cause}",
            )
    ax_delay.axhline(
        config.max_cumulative_delay_ms,
        color="#7F0000",
        linestyle="--",
        linewidth=1.1,
        label="cumulative delay budget",
    )
    ax_delay.set_ylabel("Delay (ms)")
    ax_delay.set_xlabel("Meeting time (s)")
    ax_delay.grid(alpha=0.22)
    ax_delay.legend(loc="upper left", fontsize=8, ncol=2)

    legend_patches = [
        Patch(color="#5B8DB8", alpha=0.25, label="speech event"),
        Patch(color="#E08A3C", alpha=0.30, label="double talk"),
    ]
    ax_water.legend(
        handles=ax_water.get_legend_handles_labels()[0] + legend_patches,
        labels=ax_water.get_legend_handles_labels()[1]
        + [patch.get_label() for patch in legend_patches],
        loc="upper right",
        fontsize=8,
        ncol=2,
    )
    fig.tight_layout()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=160)
    plt.close(fig)
