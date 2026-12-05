"""Merged frame-aligned diagnostics and per-frame query output."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .io_utils import ensure_dir, write_json, write_npy


def _x(frame: int, frame_count: int, left: float, width: float) -> float:
    if frame_count <= 1:
        return left
    return left + (float(frame) / float(frame_count - 1)) * width


def _polyline(
    values: list[float],
    frame_count: int,
    left: float,
    width: float,
    center_y: float,
    scale: float,
    color: str,
    opacity: float = 1.0,
) -> str:
    points = []
    for frame, value in enumerate(values):
        y = center_y - float(np.clip(value / scale, -1.0, 1.0)) * 90.0
        points.append(f"{_x(frame, frame_count, left, width):.3f},{y:.3f}")
    return (
        f'<polyline points="{" ".join(points)}" fill="none" '
        f'stroke="{color}" stroke-width="1.4" opacity="{opacity}"/>'
    )


def write_timeline_svg(
    path: Path | str,
    run_result: dict[str, Any],
) -> None:
    """Render a deterministic frame-aligned flicker/gap/pop timeline."""

    path = Path(path)
    ensure_dir(path.parent)
    truth = run_result["truth"]
    merged = run_result["merged_frames"]
    shot_reports = run_result["shot_reports"]
    fill_results = run_result["fill_results"]
    frame_count = int(truth["frame_count"])
    fps = float(truth["fps"])
    frames = np.arange(frame_count)
    before = np.asarray([row["flicker"]["residual_before"] for row in merged], dtype=np.float64)
    after = np.asarray([row["flicker"]["residual_after"] for row in merged], dtype=np.float64)
    before_scale = max(float(np.percentile(np.abs(before), 99.0)), 1.0)
    after_scale = max(float(np.percentile(np.abs(after), 99.0)), 0.1)
    scale = max(before_scale, after_scale)

    left = 116.0
    width = 1230.0
    parts: list[str] = []
    parts.append(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="1400" height="790" '
        'viewBox="0 0 1400 790">\n'
        '<rect x="0" y="0" width="1400" height="790" fill="#f7f5ef"/>\n'
        '<style>text{font-family:DejaVu Sans,Arial,sans-serif;fill:#202124}'
        '.small{font-size:11px}.label{font-size:13px}.title{font-size:22px;font-weight:bold}'
        '.mono{font-family:DejaVu Sans Mono,monospace}</style>\n'
    )
    parts.append('<text x="28" y="38" class="title">Film flicker + soundtrack repair diagnostic timeline</text>\n')
    parts.append(
        f'<text x="28" y="60" class="small">seed={truth["seed"]}  '
        f'fps={fps:g}  sample_rate={truth["sample_rate"]}  frames={frame_count}  '
        f'samples/frame={float(truth["samples_per_frame"]):g}</text>\n'
    )

    # Shot bands and separators.
    colors = ["#d8e8f3", "#e3eeda", "#f4e8cf", "#eadff1", "#d9eee9"]
    for index, shot in enumerate(shot_reports):
        x0 = _x(int(shot["start_frame"]), frame_count, left, width)
        x1 = _x(int(shot["end_frame"]), frame_count, left, width)
        parts.append(
            f'<rect x="{x0:.2f}" y="74" width="{max(x1 - x0, 1):.2f}" height="246" '
            f'fill="{colors[index % len(colors)]}" opacity="0.62"/>\n'
        )
        parts.append(
            f'<line x1="{x0:.2f}" y1="74" x2="{x0:.2f}" y2="320" stroke="#a9a69d" stroke-width="1"/>\n'
        )
        parts.append(
            f'<text x="{x0 + 6:.2f}" y="91" class="label">{html.escape(str(shot["shot_id"]))} '
            f'T={float(shot["true_period_frames"]):g}f '
            f'A={float(shot["true_amplitude"]):g}</text>\n'
        )
    parts.append('<line x1="116" y1="198" x2="1346" y2="198" stroke="#8b8b8b" stroke-width="1"/>\n')
    parts.append(_polyline(before.tolist(), frame_count, left, width, 198.0, scale, "#d97706", 0.85))
    parts.append(_polyline(after.tolist(), frame_count, left, width, 198.0, scale, "#15803d", 1.0))
    parts.append('<text x="28" y="145" class="label">Flicker residual</text>\n')
    parts.append('<text x="28" y="164" class="small" fill="#d97706">before</text>\n')
    parts.append('<text x="28" y="181" class="small" fill="#15803d">after</text>\n')
    parts.append(
        f'<text x="28" y="234" class="small">display scale ±{scale:.1f} gray</text>\n'
    )

    # Frame axis.
    tick_step = max(1, int(round(fps)))
    for frame in range(0, frame_count, tick_step):
        x = _x(frame, frame_count, left, width)
        parts.append(
            f'<line x1="{x:.2f}" y1="320" x2="{x:.2f}" y2="560" stroke="#ddd9d0" stroke-width="0.8"/>\n'
        )
        parts.append(
            f'<text x="{x:.2f}" y="580" text-anchor="middle" class="small">{frame}</text>\n'
        )
    parts.append('<line x1="116" y1="560" x2="1346" y2="560" stroke="#555" stroke-width="1"/>\n')
    parts.append('<text x="28" y="346" class="label">Audio events</text>\n')
    parts.append('<text x="28" y="368" class="small" fill="#b91c1c">gap</text>\n')
    parts.append('<text x="28" y="388" class="small" fill="#15803d">filled</text>\n')
    parts.append('<text x="28" y="408" class="small" fill="#111827">pop</text>\n')

    for index, result in enumerate(fill_results):
        start = int(result["start_sample"])
        end = int(result["end_sample"])
        start_frame = start / float(truth["samples_per_frame"])
        end_frame = end / float(truth["samples_per_frame"])
        x0 = _x(int(np.floor(start_frame)), frame_count, left, width)
        x1 = _x(int(np.ceil(end_frame)), frame_count, left, width)
        y = 340 + (index % 4) * 30
        color = "#ef4444" if result["status"] == "unfillable" else "#15803d"
        dash = ' stroke-dasharray="6 4"' if result["status"] == "unfillable" else ""
        parts.append(
            f'<rect x="{x0:.2f}" y="{y}" width="{max(x1 - x0, 4):.2f}" height="15" '
            f'fill="{color}" opacity="0.86"{dash} stroke="#4b1f1f" stroke-width="1"/>\n'
        )
        label = str(result["gap_id"])
        if result["status"] == "filled":
            label += f' A@{result["anchor_sample"]}'
        else:
            label += " RESIDUAL"
        parts.append(
            f'<text x="{x0:.2f}" y="{y - 3}" class="small">{html.escape(label)}</text>\n'
        )

    for pop in truth["pops"]:
        frame = int(pop["sample"]) / float(truth["samples_per_frame"])
        x = _x(int(frame), frame_count, left, width)
        parts.append(
            f'<polygon points="{x - 3:.2f},540 {x + 3:.2f},540 {x:.2f},530" '
            'fill="#111827"/>\n'
        )

    parts.append('<line x1="116" y1="588" x2="1346" y2="588" stroke="#d0ccc4" stroke-width="1"/>\n')
    summary_lines = [
        "shot estimates:",
        "  "
        + "  ".join(
            f'{shot["shot_id"]}: T={float(shot["estimated_period_frames"]):.3f} '
            f'(true {float(shot["true_period_frames"]):g}), '
            f'A={float(shot["estimated_amplitude"]):.2f} '
            f'(true {float(shot["true_amplitude"]):g}), '
            f'residual={float(shot["after_flicker_amplitude"]):.4f}, '
            f'conf={float(shot["frequency_confidence"]):.3f}'
            for shot in shot_reports
        ),
        "audio:",
        "  "
        + "  ".join(
            f'{result["gap_id"]}: {result["status"]}'
            + (
                f' anchor={result["anchor_sample"]}' if result["status"] == "filled" else ""
            )
            for result in fill_results
        ),
        f'frame map: {len(run_result["frame_map"])} frames, '
        f'{"exact" if run_result["report"]["frame_map"]["compare_truth"]["all_pass"] else "MISMATCH"}',
    ]
    for index, line in enumerate(summary_lines):
        parts.append(
            f'<text x="28" y="{620 + index * 23}" class="mono small">'
            f'{html.escape(line[:190])}</text>\n'
        )
    parts.append('</svg>\n')
    path.write_text("".join(parts), encoding="utf-8")


def write_frame_query(
    output_dir: Path | str,
    frame: int,
    run_result: dict[str, Any],
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    frame_count = len(run_result["merged_frames"])
    if frame < 0 or frame >= frame_count:
        raise ValueError(f"frame {frame} outside [0, {frame_count - 1}]")
    row = run_result["merged_frames"][frame]
    query = {
        "frame": int(frame),
        "time_seconds": float(row["time_seconds"]),
        "shot_id": row["shot_id"],
        "sample_span": row["sample_span"],
        "flicker": row["flicker"],
        "gap_ids": [gap["gap_id"] for gap in row["gaps"]],
        "gaps": row["gaps"],
        "pops": row["pops"],
        "fill_anchor_samples": [
            gap["anchor_sample"] for gap in row["gaps"] if gap["anchor_sample"] is not None
        ],
        "residual_gap_ids": [
            gap["gap_id"] for gap in row["gaps"] if gap["status"] == "unfillable"
        ],
        "correction_amounts": {
            "flicker_gray": float(row["flicker"]["correction_amount"]),
            "audio_gain_by_gap": {
                gap["gap_id"]: float(gap["gain"]) for gap in row["gaps"]
            },
        },
    }
    query_dir = ensure_dir(output_dir / "frame_queries")
    write_json(query_dir / f"frame_{frame:05d}.json", query)
    return query

