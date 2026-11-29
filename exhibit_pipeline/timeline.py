from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

from .config import Project
from .interlace import FieldAnalysis, analyze_interlaced, deinterlace_by_parity
from .media import read_npz_frames
from .util import sha256_file


@dataclass
class ClipRuntime:
    config: dict[str, Any]
    path: Path
    frames: np.ndarray
    frame_times_us: np.ndarray | None
    file_sha256: str
    field_analysis: FieldAnalysis | None = None
    progressive_frames: np.ndarray | None = None
    effective_fps: Fraction | None = None

    @property
    def display_aspect(self) -> float:
        return (
            float(self.config["width"])
            * float(self.config["sar"][0])
            / (float(self.config["height"]) * float(self.config["sar"][1]))
        )

    @property
    def pixel_aspect(self) -> float:
        return float(self.config["sar"][0]) / float(self.config["sar"][1])


@dataclass
class StagePlan:
    stage: dict[str, Any]
    clip: ClipRuntime
    start_tick: int
    end_tick: int
    start_frame: int
    end_frame: int
    start_sample: int
    end_sample: int
    output_frames: np.ndarray
    frame_rows: list[dict[str, Any]]
    field_analysis: FieldAnalysis | None
    texture_activity: float
    interpolated_frames: int
    real_frames_used: int
    unique_source_frames: int
    source_timestamp_us_effective: int
    timestamp_source: str
    source_frame_floor: int
    source_frame_ceil: int
    source_frame_position: str
    marker_program_s: float
    marker_target_frame: int
    marker_audio_sample_by_rate: dict[int, int]
    issues: list[dict[str, Any]] = field(default_factory=list)

    @property
    def stage_id(self) -> str:
        return str(self.stage["id"])

    @property
    def duration_ticks(self) -> int:
        return self.end_tick - self.start_tick

    @property
    def source_in_s(self) -> Fraction:
        return Fraction(str(self.stage.get("source_in_s", 0.0)))


@dataclass
class Timeline:
    project: Project
    clips: dict[str, ClipRuntime]
    stages: list[StagePlan]
    issues: list[dict[str, Any]]


def build_timeline(project: Project) -> Timeline:
    clips: dict[str, ClipRuntime] = {}
    for clip_config in project.raw["clips"]:
        clip_path = project.resolve(clip_config["path"])
        frames, times, _ = read_npz_frames(clip_path)
        runtime = ClipRuntime(
            config=clip_config,
            path=clip_path,
            frames=frames,
            frame_times_us=times,
            file_sha256=sha256_file(clip_path),
        )
        if clip_config["kind"] == "interlaced":
            analysis, _ = analyze_interlaced(frames, str(clip_config["declared_field_order"]))
            runtime.field_analysis = analysis
            runtime.progressive_frames = deinterlace_by_parity(frames, analysis.detected_order)
            runtime.effective_fps = Fraction(
                int(clip_config["field_rate"][0]), int(clip_config["field_rate"][1])
            )
        else:
            runtime.progressive_frames = frames
            runtime.effective_fps = Fraction(int(clip_config["fps"][0]), int(clip_config["fps"][1]))
        clips[clip_config["id"]] = runtime

    stages: list[StagePlan] = []
    global_issues: list[dict[str, Any]] = []
    for stage_config in sorted(project.raw["stages"], key=lambda item: float(item["start_s"])):
        plan = _build_stage(project, stage_config, clips[stage_config["clip_id"]])
        stages.append(plan)
        global_issues.extend(plan.issues)

    _verify_contiguous(project, stages)
    return Timeline(project=project, clips=clips, stages=stages, issues=global_issues)


def _build_stage(project: Project, stage: dict[str, Any], clip: ClipRuntime) -> StagePlan:
    tb = project.timebase
    start_tick = tb.seconds_to_ticks(stage["start_s"])
    end_tick = tb.seconds_to_ticks(stage["end_s"])
    start_frame = _aligned_frame(start_tick, tb.ticks_per_target_frame)
    end_frame = _aligned_frame(end_tick, tb.ticks_per_target_frame)
    start_sample = tb.ticks_to_samples(start_tick, tb.audio_rate)
    end_sample = tb.ticks_to_samples(end_tick, tb.audio_rate)
    output_count = end_frame - start_frame

    issues: list[dict[str, Any]] = []
    expected_timestamp = int(
        round(float(clip.config["archive_start_us"]) + float(stage.get("source_in_s", 0.0)) * 1_000_000)
    )
    supplied = stage.get("source_timestamp_us")
    if supplied is None:
        source_timestamp = expected_timestamp
        timestamp_source = "recovered_from_clip_archive_start_and_source_in"
        issues.append(
            _issue(
                "TIMESTAMP_MISSING_RECOVERED",
                "warning",
                stage["id"],
                clip.config["id"],
                "源时间戳缺失，按片段归档起点 + source_in 回填",
                {
                    "expected_us": expected_timestamp,
                    "stage_start_tick": start_tick,
                    "recover_rule": "clip.archive_start_us + source_in_s*1e6",
                },
            )
        )
    else:
        source_timestamp = int(supplied)
        timestamp_source = "curation_marker"
        if abs(source_timestamp - expected_timestamp) > 1:
            issues.append(
                _issue(
                    "TIMESTAMP_INCONSISTENT",
                    "warning",
                    stage["id"],
                    clip.config["id"],
                    "策展时间戳与归档起点 + source_in 不一致，保留策展值用于对照",
                    {
                        "curation_us": source_timestamp,
                        "derived_us": expected_timestamp,
                        "delta_us": source_timestamp - expected_timestamp,
                    },
                )
            )

    fps = clip.effective_fps
    if fps is None or clip.progressive_frames is None:
        raise ValueError(f"clip not initialized: {clip.config['id']}")
    source_in = Fraction(str(stage.get("source_in_s", 0.0)))
    conversion_mode = str(clip.config.get("frame_handling", "nearest"))
    output_frames = np.empty((output_count, clip.frames.shape[1], clip.frames.shape[2], 3), dtype=np.uint8)
    frame_rows: list[dict[str, Any]] = []
    interpolated = 0
    source_slots: set[int] = set()
    real_frames = 0

    interlaced = clip.config["kind"] == "interlaced"
    for output_index in range(output_count):
        target_tick = start_tick + output_index * tb.ticks_per_target_frame
        relative_s = Fraction(target_tick - start_tick, tb.tick_hz)
        clip_time = source_in + relative_s
        position = clip_time * fps
        floor_index = int(position.numerator // position.denominator)
        ceil_index = int((position.numerator + position.denominator - 1) // position.denominator)
        fraction = position - floor_index
        floor_index = int(np.clip(floor_index, 0, clip.progressive_frames.shape[0] - 1))
        ceil_index = int(np.clip(ceil_index, 0, clip.progressive_frames.shape[0] - 1))
        is_interpolated = False
        if fraction == 0:
            selected_index = floor_index
            method = "deinterlace_bob_direct" if interlaced else "direct"
            frame = clip.progressive_frames[selected_index]
        elif conversion_mode == "blend" and not interlaced:
            frame = _blend(clip.progressive_frames[floor_index], clip.progressive_frames[ceil_index], float(fraction))
            selected_index = floor_index
            method = "blend_interpolated"
            is_interpolated = True
            interpolated += 1
        else:
            midpoint = fraction >= Fraction(1, 2)
            selected_index = ceil_index if midpoint else floor_index
            method = "deinterlace_bob_nearest" if interlaced else "nearest_hold"
            frame = clip.progressive_frames[selected_index]
        output_frames[output_index] = frame
        source_slots.add(selected_index)
        if not is_interpolated:
            real_frames += 1
        frame_rows.append(
            {
                "stage_id": stage["id"],
                "output_frame": start_frame + output_index,
                "output_tick": target_tick,
                "output_time_s": float(Fraction(target_tick, tb.tick_hz)),
                "source_position": f"{position.numerator}/{position.denominator}",
                "source_frame_floor": floor_index,
                "source_frame_ceil": ceil_index,
                "selected_source_frame": selected_index,
                "fraction": round(float(fraction), 9),
                "method": method,
                "is_interpolated": bool(is_interpolated),
                "counts_as_real_for_bitrate": not is_interpolated,
            }
        )

    texture_activity = _texture_activity(output_frames, frame_rows)
    marker_program_s = float(stage["start_s"]) + float(stage.get("marker_offset_s", 1.0))
    marker_target_frame = int(round((marker_program_s - float(stage["start_s"])) * float(tb.target_fps)))
    marker_samples = {}
    marker_relative_s = Fraction(str(stage.get("marker_offset_s", 1.0)))
    for terminal in project.raw["terminals"].values():
        rate = int(terminal["audio_rate"])
        marker_samples[rate] = int(round(marker_relative_s * rate))

    start_source_position = source_in * fps
    return StagePlan(
        stage=stage,
        clip=clip,
        start_tick=start_tick,
        end_tick=end_tick,
        start_frame=start_frame,
        end_frame=end_frame,
        start_sample=start_sample,
        end_sample=end_sample,
        output_frames=output_frames,
        frame_rows=frame_rows,
        field_analysis=clip.field_analysis,
        texture_activity=texture_activity,
        interpolated_frames=interpolated,
        real_frames_used=real_frames,
        unique_source_frames=len(source_slots),
        source_timestamp_us_effective=source_timestamp,
        timestamp_source=timestamp_source,
        source_frame_floor=int(start_source_position.numerator // start_source_position.denominator),
        source_frame_ceil=int(
            (start_source_position.numerator + start_source_position.denominator - 1)
            // start_source_position.denominator
        ),
        source_frame_position=f"{start_source_position.numerator}/{start_source_position.denominator}",
        marker_program_s=marker_program_s,
        marker_target_frame=marker_target_frame,
        marker_audio_sample_by_rate=marker_samples,
        issues=issues,
    )


def _blend(a: np.ndarray, b: np.ndarray, weight: float) -> np.ndarray:
    mixed = a.astype(np.float32) * (1.0 - weight) + b.astype(np.float32) * weight
    return np.clip(np.rint(mixed), 0, 255).astype(np.uint8)


def _texture_activity(frames: np.ndarray, rows: list[dict[str, Any]]) -> float:
    metrics: list[float] = []
    for frame, row in zip(frames, rows):
        if row["is_interpolated"]:
            continue
        gray = (
            frame[..., 0].astype(np.float32) * 0.2126
            + frame[..., 1].astype(np.float32) * 0.7152
            + frame[..., 2].astype(np.float32) * 0.0722
        )
        if float(gray.mean()) > 245.0:
            continue
        padded = np.pad(gray, 1, mode="edge")
        laplacian = (
            padded[1:-1, :-2]
            + padded[1:-1, 2:]
            + padded[:-2, 1:-1]
            + padded[2:, 1:-1]
            - 4.0 * gray
        )
        metrics.append(float(np.abs(laplacian).mean()))
        if len(metrics) >= 60:
            break
    return float(np.mean(metrics)) if metrics else 0.0


def _aligned_frame(tick: int, ticks_per_frame: int) -> int:
    if tick % ticks_per_frame:
        raise ValueError(f"tick {tick} is not target-frame aligned ({ticks_per_frame})")
    return tick // ticks_per_frame


def _verify_contiguous(project: Project, stages: list[StagePlan]) -> None:
    previous_end = 0
    for index, stage in enumerate(stages):
        if index == 0 and stage.start_tick != 0:
            raise ValueError("timeline must start at tick 0")
        if previous_end != stage.start_tick:
            raise ValueError(f"non-contiguous integer timeline at {stage.stage_id}")
        if stage.start_tick != stage.start_frame * project.timebase.ticks_per_target_frame:
            raise ValueError(f"frame/tick mapping mismatch at {stage.stage_id}")
        if stage.end_tick != stage.end_frame * project.timebase.ticks_per_target_frame:
            raise ValueError(f"frame/tick mapping mismatch at end of {stage.stage_id}")
        previous_end = stage.end_tick


def _issue(
    code: str,
    severity: str,
    stage_id: str,
    clip_id: str,
    message: str,
    evidence: dict[str, Any],
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "stage_id": stage_id,
        "clip_id": clip_id,
        "terminal_id": "",
        "message": message,
        "evidence": evidence,
        "recompute_locator": {
            "stage_id": stage_id,
            "clip_id": clip_id,
            "table": "timeline/crosswalk.csv",
        },
    }

