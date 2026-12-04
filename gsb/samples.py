import copy
from pathlib import Path

import numpy as np
from PIL import Image

from .utils import write_json


STEP_TOOL = {
    1: "wrench",
    2: "wrench",
    3: "wrench",
    4: "wrench",
    5: "driver",
    6: "driver",
    7: "driver",
    8: "gauge",
}
STEP_HAND = {
    1: True,
    2: True,
    3: True,
    4: False,
    5: True,
    6: True,
    7: True,
    8: True,
}
STEP_TOOL_X = {
    1: 45,
    2: 58,
    3: 61,
    4: 58,
    5: 57,
    6: 60,
    7: 63,
    8: 54,
}

TOOL_STYLE = {
    "wrench": {"color": [35, 85, 220], "width": 12, "height": 52, "y": 33},
    "driver": {"color": [220, 65, 45], "width": 10, "height": 52, "y": 33},
    "gauge": {"color": [45, 200, 105], "width": 16, "height": 46, "y": 33},
}

WORKPIECE_BOX = [68, 31, 62, 50]
WORKPIECE_COLOR = [185, 170, 45]
HAND_COLOR = [235, 150, 130]
BACKGROUND = [28, 28, 28]


def _draw_rect(canvas, box, color, noise):
    x, y, width, height = [int(value) for value in box]
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(canvas.shape[1], x + width)
    y1 = min(canvas.shape[0], y + height)
    if x1 <= x0 or y1 <= y0:
        return
    tint = noise[y0:y1, x0:x1, :]
    canvas[y0:y1, x0:x1, :] = np.clip(
        np.asarray(color, dtype=np.int16)[None, None, :] + tint, 0, 255
    ).astype(np.uint8)


def _render_frame(seed, frame_index, step_no, occlusion, jitter):
    rng = np.random.default_rng(seed * 100003 + frame_index * 7919)
    height, width = 120, 160
    base = np.full((height, width, 3), BACKGROUND, dtype=np.int16)
    base += rng.integers(-4, 5, size=(height, width, 1), dtype=np.int16)
    canvas = np.clip(base, 0, 255).astype(np.uint8)
    noise = rng.integers(-5, 6, size=(height, width, 3), dtype=np.int16)
    _draw_rect(canvas, WORKPIECE_BOX, WORKPIECE_COLOR, noise)

    tool = STEP_TOOL[step_no]
    style = TOOL_STYLE[tool]
    tool_x = STEP_TOOL_X[step_no]
    _draw_rect(
        canvas,
        [tool_x, style["y"], style["width"], style["height"]],
        style["color"],
        noise,
    )

    hand_present = STEP_HAND[step_no] and not jitter
    if hand_present:
        hidden_height = 44 if occlusion else 24
        hidden_height += int(rng.integers(-1, 2))
        hand_box = [tool_x - 4, style["y"], style["width"] + 8, max(16, hidden_height)]
        _draw_rect(canvas, hand_box, HAND_COLOR, noise * 2)
    return Image.fromarray(canvas, mode="RGB")


def _truth_from_stages(case_id, stages, template_steps):
    boundaries = [stage["start_frame"] for stage in stages[1:]]
    seen = []
    omissions = []
    inversions = []
    rollbacks = []
    previous_occurrence = {}
    for step_no in [stage["step_no"] for stage in stages]:
        if step_no not in seen:
            seen.append(step_no)
    for step_no in template_steps:
        if step_no not in seen:
            omissions.append(step_no)

    path_steps = [stage["step_no"] for stage in stages]
    for index in range(1, len(path_steps)):
        if path_steps[index] < path_steps[index - 1]:
            source = path_steps[index - 1]
            target = path_steps[index]
            if target in path_steps[:index]:
                rollbacks.append(
                    {
                        "from_step": source,
                        "to_step": target,
                        "repeat_stage_index": index,
                    }
                )
            else:
                inversions.append([source, target])
    return {
        "case_id": case_id,
        "boundaries": boundaries,
        "stage_steps": path_steps,
        "stages": copy.deepcopy(stages),
        "omissions": omissions,
        "inversions": inversions,
        "rollbacks": rollbacks,
    }


CASES = {
    "normal": {
        "seed": 101,
        "steps": [1, 2, 3, 4, 5, 6, 7, 8],
        "durations": [9, 8, 10, 11, 7, 10, 10, 7],
        "occlusion_stages": [],
        "jitter_stage": 1,
        "note": "标准八步流程，无跳步、倒置或回退",
    },
    "skip": {
        "seed": 202,
        "steps": [1, 2, 3, 4, 5, 6, 8],
        "durations": [9, 9, 10, 9, 8, 10, 17],
        "occlusion_stages": [],
        "jitter_stage": 2,
        "note": "跳过步骤 7（锁紧螺钉）",
    },
    "inversion": {
        "seed": 303,
        "steps": [1, 2, 4, 3, 5, 6, 7, 8],
        "durations": [9, 8, 10, 11, 7, 10, 9, 7],
        "occlusion_stages": [],
        "jitter_stage": 1,
        "note": "步骤 4 与步骤 3 顺序倒置",
    },
    "rollback": {
        "seed": 404,
        "steps": [1, 2, 3, 2, 3, 4, 5, 6, 7, 8],
        "durations": [10, 10, 9, 11, 8, 11, 11, 10, 11, 11],
        "occlusion_stages": [],
        "jitter_stage": 4,
        "note": "步骤 3 后回退到步骤 2 重做，再返回步骤 3",
    },
    "occlusion": {
        "seed": 505,
        "steps": [1, 2, 3, 4, 5, 6, 7, 8],
        "durations": [9, 10, 12, 10, 8, 10, 8, 7],
        "occlusion_stages": [2, 5],
        "jitter_stage": 3,
        "note": "步骤 3 与步骤 6 严重遮挡，应进入人工复核",
    },
    "mixed": {
        "seed": 606,
        "steps": [1, 2, 3, 2, 3, 4, 5, 6, 8],
        "durations": [10, 10, 9, 11, 8, 11, 11, 11, 11],
        "occlusion_stages": [0, 2, 3],
        "jitter_stage": 5,
        "note": "跳步 7、回退 3→2，且首段与复做阶段严重遮挡",
    },
}


def _build_stages(spec):
    stages = []
    start = 0
    for index, (step_no, duration) in enumerate(zip(spec["steps"], spec["durations"])):
        stages.append(
            {
                "stage_index": index,
                "step_no": step_no,
                "start_frame": start,
                "end_frame": start + duration - 1,
                "occlusion": index in set(spec["occlusion_stages"]),
            }
        )
        start += duration
    return stages


def _manifest(case_id, spec, stages, template_id):
    tools = {}
    areas = {}
    for tool, style in TOOL_STYLE.items():
        tools[tool] = style["color"]
        areas[tool] = style["width"] * style["height"]
    return {
        "case_id": case_id,
        "fps": 12.0,
        "frame_count": stages[-1]["end_frame"] + 1,
        "seed": spec["seed"],
        "template_id": template_id,
        "note": spec["note"],
        "image": {"height": 120, "width": 160},
        "image_pattern": "frames/frame_*.png",
        "priors": {
            "colors": {
                "hand": HAND_COLOR,
                "workpiece": WORKPIECE_COLOR,
                "tools": tools,
            },
            "expected_area": {
                "hand": 504,
                "workpiece": WORKPIECE_BOX[2] * WORKPIECE_BOX[3],
                "tools": areas,
            },
            "spatial": {
                "workpiece": WORKPIECE_BOX,
                "tool_zones": {
                    "wrench": [45, 20, 35, 68],
                    "driver": [45, 20, 35, 68],
                    "gauge": [45, 20, 35, 68],
                },
            },
        },
    }


def generate_case(samples_dir, case_id, spec, template_id, force=False, template_steps=None):
    samples_dir = Path(samples_dir)
    case_dir = samples_dir / case_id
    frames_dir = case_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    stages = _build_stages(spec)
    manifest = _manifest(case_id, spec, stages, template_id)
    expected_count = stages[-1]["end_frame"] + 1
    frame_paths = [
        frames_dir / f"frame_{index:04d}.png" for index in range(expected_count)
    ]
    if force or not all(path.exists() for path in frame_paths):
        for stage in stages:
            for frame_index in range(stage["start_frame"], stage["end_frame"] + 1):
                jitter = (
                    frame_index == stage["start_frame"] + 2
                    and stage["stage_index"] == spec.get("jitter_stage")
                )
                image = _render_frame(
                    spec["seed"],
                    frame_index,
                    stage["step_no"],
                    stage["occlusion"],
                    jitter,
                )
                image.save(frame_paths[frame_index], format="PNG", optimize=False)
    manifest["frames"] = [f"frames/{path.name}" for path in frame_paths]
    write_json(case_dir / "manifest.json", manifest)

    public_stages = [
        {
            "stage_index": stage["stage_index"],
            "step_no": stage["step_no"],
            "start_frame": stage["start_frame"],
            "end_frame": stage["end_frame"],
        }
        for stage in stages
    ]
    truth = _truth_from_stages(case_id, public_stages, template_steps or list(STEP_TOOL))
    truth["occlusion_intervals"] = [
        {
            "start_frame": stage["start_frame"],
            "end_frame": stage["end_frame"],
            "stage_index": stage["stage_index"],
            "step_no": stage["step_no"],
        }
        for stage in stages
        if stage["occlusion"]
    ]
    write_json(case_dir / "truth.json", truth)
    return {
        "case_id": case_id,
        "directory": case_id,
        "seed": spec["seed"],
        "frame_count": expected_count,
        "stage_count": len(stages),
        "omissions": truth["omissions"],
        "inversions": truth["inversions"],
        "rollbacks": [
            [item["from_step"], item["to_step"]] for item in truth["rollbacks"]
        ],
        "occlusion_intervals": truth["occlusion_intervals"],
        "note": spec["note"],
    }


def generate_samples(samples_dir, force=False, template_steps=None):
    samples_dir = Path(samples_dir)
    samples_dir.mkdir(parents=True, exist_ok=True)
    index = {
        "template_id": "WST-BOLT-INSPECT-v1",
        "generator": "gsb.samples",
        "cases": [],
    }
    for case_id, spec in CASES.items():
        index["cases"].append(
            generate_case(
                samples_dir,
                case_id,
                spec,
                "WST-BOLT-INSPECT-v1",
                force=force,
                template_steps=template_steps,
            )
        )
    write_json(samples_dir / "index.json", index)
    readme = """# 合成基准片段

这些片段由 `gsb.samples` 以固定种子确定性生成，每个目录包含：

- `frames/frame_XXXX.png`：160×120 的手部/工具/工件色块与噪声帧
- `manifest.json`：帧率、颜色先验、工位空间先验与模板编号
- `truth.json`：仅供基准评估使用的人工真值（阶段边界、跳步、倒置、回退、遮挡区间）

分析内核只读取 `manifest.json`，基准评估器才读取 `truth.json`。重新生成：

```bash
python3 run_analysis.py generate --force
```
"""
    (samples_dir / "README.md").write_text(readme, encoding="utf-8")
    return index
