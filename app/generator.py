"""Deterministic inspection-video + missing-mask generator.

The generator is the ONLY component that writes the independent truth file.
The detection / completion pipeline never reads ``truth.json``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .config import DATASETS_DIR, DEFAULT_FPS, DEFAULT_SEED, ensure_dirs
from .imaging import mean_abs_frame_diff
from .masking import validate_intervals
from .render import MovingBlock, build_background, render_frame

DEMO_SCENARIO = "demo"
SHORT_SCENARIO = "short"
LONG_SCENARIO = "long"
TURN_STRESS_SCENARIO = "turn_stress"
SCENARIOS = (DEMO_SCENARIO, SHORT_SCENARIO, LONG_SCENARIO, TURN_STRESS_SCENARIO)


@dataclass
class ScenePlan:
    scenario: str
    n_frames: int
    height: int
    width: int
    fps: float
    block: MovingBlock
    gaps: list[tuple[int, int]]
    mask_diff_threshold: float


def scenario_plan(
    scenario: str,
    seed: int = DEFAULT_SEED,
    n_frames: int | None = None,
    height: int = 128,
    width: int = 160,
    fps: float = DEFAULT_FPS,
    intervals: list[tuple[int, int]] | None = None,
    diff_threshold: float = 8.0,
) -> ScenePlan:
    """Build the deterministic scene plan for a named scenario or custom gaps."""
    del seed  # the renderer/block geometry is fixed; seed drives textures/RNG only
    if scenario not in SCENARIOS and intervals is None:
        raise ValueError(f"未知场景: {scenario!r}，可选 {SCENARIOS}")

    if scenario == DEMO_SCENARIO:
        n_frames = int(n_frames or 36)
        block = MovingBlock(
            color=(216, 124, 46), width=24, height=20,
            x0=12.0, y0=62.0, vx=3.0, vy=1.0,
        )
        gaps = [(7, 8), (22, 27)]
    elif scenario == SHORT_SCENARIO:
        n_frames = int(n_frames or 24)
        block = MovingBlock(
            color=(52, 120, 200), width=22, height=18,
            x0=16.0, y0=96.0, vx=4.0, vy=-1.0,
        )
        gaps = [(6, 7)]
    elif scenario == LONG_SCENARIO:
        n_frames = int(n_frames or 30)
        block = MovingBlock(
            color=(210, 70, 70), width=28, height=22,
            x0=120.0, y0=30.0, vx=-2.0, vy=2.0,
        )
        gaps = [(10, 16)]
    elif scenario == TURN_STRESS_SCENARIO:
        n_frames = int(n_frames or 36)
        block = MovingBlock(
            color=(46, 160, 110), width=26, height=20,
            x0=18.0, y0=74.0, vx=4.0, vy=0.0,
            turn_frame=17, vx2=-4.0, vy2=0.0,
        )
        gaps = [(14, 20)]
    else:
        # Custom intervals: reuse the demo block trajectory.
        n_frames = int(n_frames or 30)
        block = MovingBlock(
            color=(216, 124, 46), width=24, height=20,
            x0=12.0, y0=62.0, vx=3.0, vy=1.0,
        )
        gaps = []

    if intervals is not None:
        gaps = [tuple(pair) for pair in intervals]  # type: ignore[assignment]
    gaps = validate_intervals(n_frames, gaps)
    return ScenePlan(
        scenario=scenario,
        n_frames=n_frames,
        height=height,
        width=width,
        fps=float(fps),
        block=block,
        gaps=list(gaps),
        mask_diff_threshold=float(diff_threshold),
    )


def dataset_id_for(plan: ScenePlan, seed: int) -> str:
    payload = {
        "seed": int(seed),
        "scenario": plan.scenario,
        "n_frames": plan.n_frames,
        "height": plan.height,
        "width": plan.width,
        "fps": plan.fps,
        "gaps": plan.gaps,
        "diff_threshold": plan.mask_diff_threshold,
        "block": {
            "color": list(plan.block.color),
            "width": plan.block.width,
            "height": plan.block.height,
            "x0": plan.block.x0,
            "y0": plan.block.y0,
            "vx": plan.block.vx,
            "vy": plan.block.vy,
            "turn_frame": plan.block.turn_frame,
            "vx2": plan.block.vx2,
            "vy2": plan.block.vy2,
        },
    }
    digest = hashlib.sha1(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:12]
    return f"ds_{seed}_{digest}"


def render_clean_video(plan: ScenePlan, seed: int) -> np.ndarray:
    background = build_background(seed, plan.height, plan.width)
    frames = np.empty(
        (plan.n_frames, plan.height, plan.width, 3), dtype=np.uint8
    )
    for frame_index in range(plan.n_frames):
        frames[frame_index] = render_frame(background, plan.block, frame_index)
    return frames


def build_truth(plan: ScenePlan, seed: int, dataset_id: str) -> dict[str, Any]:
    """Independent ground-truth record: gap bounds + true block motion."""
    gaps_truth: list[dict[str, Any]] = []
    for gap_index, (start, end) in enumerate(plan.gaps):
        motion_by_frame = []
        for frame_index in range(start, end + 1):
            dx, dy = plan.block.motion_vector_at(frame_index)
            motion_by_frame.append(
                {"frame": frame_index, "dx": float(dx), "dy": float(dy)}
            )
        # Representative constant vector when the block is linear over the gap.
        vectors = {(item["dx"], item["dy"]) for item in motion_by_frame}
        if len(vectors) == 1:
            dx, dy = next(iter(vectors))
            motion_vector: dict[str, Any] | None = {
                "dx": float(dx),
                "dy": float(dy),
                "unit": "pixels_per_frame",
                "mode": "linear",
            }
        else:
            motion_vector = None
        before_x, before_y = plan.block.position_at(start - 1)
        after_x, after_y = plan.block.position_at(end + 1)
        gaps_truth.append(
            {
                "gap_id": f"gap_{gap_index:02d}",
                "start_frame": int(start),
                "end_frame": int(end),
                "length": int(end - start + 1),
                "start_time_sec": round(start / plan.fps, 6),
                "end_time_sec": round(end / plan.fps, 6),
                "block": {
                    "color": list(plan.block.color),
                    "width": int(plan.block.width),
                    "height": int(plan.block.height),
                },
                "motion_vector": motion_vector,
                "motion_by_frame": motion_by_frame,
                "positions": {
                    "at_start_minus_1": {"x": float(before_x), "y": float(before_y)},
                    "at_end_plus_1": {"x": float(after_x), "y": float(after_y)},
                },
            }
        )
    return {
        "dataset_id": dataset_id,
        "seed": int(seed),
        "fps": plan.fps,
        "frame_count": plan.n_frames,
        "width": plan.width,
        "height": plan.height,
        "note": "独立真值文件，仅供验收核对；缺帧定位与补全计算不得读取本文件。",
        "gaps": gaps_truth,
    }


def build_meta(plan: ScenePlan, seed: int, dataset_id: str) -> dict[str, Any]:
    return {
        "dataset_id": dataset_id,
        "seed": int(seed),
        "scenario": plan.scenario,
        "frame_count": plan.n_frames,
        "width": plan.width,
        "height": plan.height,
        "fps": plan.fps,
        "channels": 3,
        "placeholder": "black_zero",
        "mask_convention": "1 = device-recorded missing frame",
        "mask_diff_threshold": plan.mask_diff_threshold,
        "gaps": [
            {"start_frame": int(start), "end_frame": int(end)}
            for start, end in plan.gaps
        ],
        "files": {
            "frames": "frames.npy",
            "mask": "mask.npy",
            "truth": "truth.json",
            "meta": "meta.json",
        },
    }


def generate_bundle(
    seed: int = DEFAULT_SEED,
    scenario: str = DEMO_SCENARIO,
    n_frames: int | None = None,
    height: int = 128,
    width: int = 160,
    fps: float = DEFAULT_FPS,
    intervals: list[list[int] | tuple[int, int]] | None = None,
    diff_threshold: float = 8.0,
    out_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Generate and persist a deterministic dataset bundle.

    When ``out_dir`` is None the bundle is written under
    ``data/datasets/<dataset_id>/``. Returns a manifest with paths and arrays.
    """
    ensure_dirs()
    interval_pairs = None if intervals is None else [tuple(pair) for pair in intervals]  # type: ignore[arg-type]
    plan = scenario_plan(
        scenario=scenario,
        seed=seed,
        n_frames=n_frames,
        height=height,
        width=width,
        fps=fps,
        intervals=interval_pairs,
        diff_threshold=diff_threshold,
    )
    dataset_id = dataset_id_for(plan, seed)
    target_dir = Path(out_dir) if out_dir is not None else DATASETS_DIR / dataset_id
    target_dir.mkdir(parents=True, exist_ok=True)

    clean_frames = render_clean_video(plan, seed)
    mask = np.zeros(plan.n_frames, dtype=np.uint8)
    for start, end in plan.gaps:
        mask[start:end + 1] = 1

    # The recorded clip has black device placeholders at missing slots.
    recorded_frames = clean_frames.copy()
    recorded_frames[mask == 1] = 0

    gap_evidence: list[dict[str, Any]] = []
    for start, end in plan.gaps:
        gap_evidence.append(
            {
                "start_frame": int(start),
                "end_frame": int(end),
                "left_junction_mean_abs_diff": (
                    round(mean_abs_frame_diff(recorded_frames[start - 1], recorded_frames[start]), 4)
                    if start > 0 else None
                ),
                "right_junction_mean_abs_diff": (
                    round(mean_abs_frame_diff(recorded_frames[end], recorded_frames[end + 1]), 4)
                    if end < plan.n_frames - 1 else None
                ),
                "diff_threshold": plan.mask_diff_threshold,
            }
        )

    truth = build_truth(plan, seed, dataset_id)
    meta = build_meta(plan, seed, dataset_id)
    meta["mask_generation"] = {
        "rule": "specified inclusive intervals; consecutive mask runs written; junction diffs compared with diff_threshold",
        "diff_threshold": plan.mask_diff_threshold,
        "gaps": gap_evidence,
    }

    frames_path = target_dir / "frames.npy"
    mask_path = target_dir / "mask.npy"
    truth_path = target_dir / "truth.json"
    meta_path = target_dir / "meta.json"
    np.save(frames_path, recorded_frames)
    np.save(mask_path, mask)
    truth_path.write_text(
        json.dumps(truth, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    meta_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    return {
        "dataset_id": dataset_id,
        "dir": str(target_dir),
        "meta": meta,
        "truth": truth,
        "frames": recorded_frames,
        "clean_frames": clean_frames,
        "mask": mask,
        "paths": {
            "frames": str(frames_path),
            "mask": str(mask_path),
            "truth": str(truth_path),
            "meta": str(meta_path),
        },
    }


def load_meta(dataset_dir: Path | str) -> dict[str, Any]:
    return json.loads((Path(dataset_dir) / "meta.json").read_text(encoding="utf-8"))


def list_dataset_dirs() -> list[Path]:
    if not DATASETS_DIR.exists():
        return []
    return sorted(path for path in DATASETS_DIR.iterdir() if path.is_dir() and (path / "meta.json").exists())
