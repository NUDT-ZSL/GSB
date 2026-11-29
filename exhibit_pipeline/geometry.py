from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator

import numpy as np

from .media import resize_frame_bilinear
from .timeline import StagePlan
from .util import even_round


@dataclass
class GeometryPlan:
    stage_id: str
    terminal_id: str
    source_width: int
    source_height: int
    source_sar: tuple[int, int]
    source_dar: float
    target_width: int
    target_height: int
    target_dar: float
    content_x: int
    content_y: int
    content_width: int
    content_height: int
    sampled_across_width: float
    effective_dar: float
    dar_error: float
    left_bar: int
    right_bar: int
    top_bar: int
    bottom_bar: int
    bar_overflow_px: int
    bar_fraction: float
    within_canvas: bool
    within_dar_tolerance: bool
    fit_mode: str

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return (
            self.content_x,
            self.content_y,
            self.content_x + self.content_width,
            self.content_y + self.content_height,
        )

    def report_row(self) -> dict[str, Any]:
        return {
            "stage_id": self.stage_id,
            "terminal_id": self.terminal_id,
            "source_width": self.source_width,
            "source_height": self.source_height,
            "source_sar": f"{self.source_sar[0]}:{self.source_sar[1]}",
            "source_dar": round(self.source_dar, 9),
            "target_width": self.target_width,
            "target_height": self.target_height,
            "target_dar": round(self.target_dar, 9),
            "content_x": self.content_x,
            "content_y": self.content_y,
            "content_width": self.content_width,
            "content_height": self.content_height,
            "sampled_across_width": round(self.sampled_across_width, 6),
            "effective_dar": round(self.effective_dar, 9),
            "dar_error": round(self.dar_error, 9),
            "left_bar": self.left_bar,
            "right_bar": self.right_bar,
            "top_bar": self.top_bar,
            "bottom_bar": self.bottom_bar,
            "bar_overflow_px": self.bar_overflow_px,
            "bar_fraction": round(self.bar_fraction, 9),
            "within_canvas": self.within_canvas,
            "within_dar_tolerance": self.within_dar_tolerance,
            "fit_mode": self.fit_mode,
        }


def plan_geometry(stage: StagePlan, terminal: dict[str, Any], terminal_id: str) -> GeometryPlan:
    source_width = int(stage.clip.config["width"])
    source_height = int(stage.clip.config["height"])
    sar_num = int(stage.clip.config["sar"][0])
    sar_den = int(stage.clip.config["sar"][1])
    source_dar = source_width * sar_num / (source_height * sar_den)
    target_width = int(terminal["width"])
    target_height = int(terminal["height"])
    target_dar = target_width / target_height
    fit = str(terminal.get("fit", "contain"))
    if fit != "contain":
        raise ValueError(f"unsupported fit mode: {fit}")
    if source_dar >= target_dar:
        content_width = target_width
        content_height = even_round(target_width / source_dar)
    else:
        content_height = target_height
        content_width = even_round(target_height * source_dar)
    content_width = min(content_width, target_width)
    content_height = min(content_height, target_height)
    content_x = (target_width - content_width) // 2
    content_y = (target_height - content_height) // 2
    left = content_x
    right = target_width - (content_x + content_width)
    top = content_y
    bottom = target_height - (content_y + content_height)
    overflow = max(0, -content_x) + max(0, -content_y) + max(0, -(target_width - content_x - content_width)) + max(
        0, -(target_height - content_y - content_height)
    )
    effective_dar = content_width / content_height
    dar_error = abs(effective_dar / source_dar - 1.0)
    sampled_across_width = source_width * sar_num / sar_den
    max_black_overflow = int(terminal.get("max_black_overflow_px", 0))
    return GeometryPlan(
        stage_id=stage.stage_id,
        terminal_id=terminal_id,
        source_width=source_width,
        source_height=source_height,
        source_sar=(sar_num, sar_den),
        source_dar=source_dar,
        target_width=target_width,
        target_height=target_height,
        target_dar=target_dar,
        content_x=content_x,
        content_y=content_y,
        content_width=content_width,
        content_height=content_height,
        sampled_across_width=sampled_across_width,
        effective_dar=effective_dar,
        dar_error=dar_error,
        left_bar=left,
        right_bar=right,
        top_bar=top,
        bottom_bar=bottom,
        bar_overflow_px=overflow,
        bar_fraction=(target_width * target_height - content_width * content_height)
        / (target_width * target_height),
        within_canvas=overflow <= max_black_overflow,
        within_dar_tolerance=dar_error <= float(terminal.get("max_aspect_error", 0.005)),
        fit_mode=fit,
    )


def compose_geometry_frame(frame: np.ndarray, plan: GeometryPlan) -> np.ndarray:
    resized = resize_frame_bilinear(frame, plan.content_height, plan.content_width)
    canvas = np.zeros((plan.target_height, plan.target_width, 3), dtype=np.uint8)
    y0, y1 = plan.content_y, plan.content_y + plan.content_height
    x0, x1 = plan.content_x, plan.content_x + plan.content_width
    canvas[y0:y1, x0:x1] = resized
    return canvas


def iter_geometry_frames(stage: StagePlan, plan: GeometryPlan) -> Iterator[np.ndarray]:
    for frame in stage.output_frames:
        yield compose_geometry_frame(frame, plan)


def plan_all_geometry(
    stages: list[StagePlan],
    project_terminals: dict[str, dict[str, Any]],
) -> dict[tuple[str, str], GeometryPlan]:
    result: dict[tuple[str, str], GeometryPlan] = {}
    for terminal_id, terminal in project_terminals.items():
        for stage in stages:
            result[(stage.stage_id, terminal_id)] = plan_geometry(stage, terminal, terminal_id)
    return result

