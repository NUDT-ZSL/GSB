"""数据集读取与输入校验。

校验内容：帧文件存在性、帧尺寸一致性、帧号连续性、标定测量点坐标范围。
任何不合格帧产生 :class:`InputError`（代码 ``E_INPUT``），由编排层写入
stderr 与错误清单，该帧被跳过，合法帧进入后续校正流程。
"""
from __future__ import annotations
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import numpy as np
from PIL import Image

from .config import Config


@dataclass
class InputError:
    code: str
    kind: str
    message: str
    frame_id: Optional[str] = None
    frame_no: Optional[int] = None
    point_id: Optional[str] = None

    def stderr_line(self) -> str:
        parts = [self.code]
        if self.frame_id is not None:
            parts.append(f"frame={self.frame_id}")
        if self.frame_no is not None:
            parts.append(f"frame_no={self.frame_no}")
        if self.point_id is not None:
            parts.append(f"point={self.point_id}")
        parts.append(f"kind={self.kind}")
        parts.append(self.message)
        return " ".join(parts)

    def to_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "kind": self.kind, "frame_id": self.frame_id,
                "frame_no": self.frame_no, "point_id": self.point_id, "message": self.message}


@dataclass
class FrameInput:
    index: int
    frame_id: str
    frame_no: int
    camera_id: str
    image: np.ndarray
    params: Dict[str, Any]
    points: List[Dict[str, Any]]
    contours: Dict[str, Any]
    data_dir: Path

    @property
    def width(self) -> int:
        return int(self.image.shape[1])

    @property
    def height(self) -> int:
        return int(self.image.shape[0])


def _read_json(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_camera_table(data_dir: str | Path) -> Dict[str, Dict[str, Any]]:
    """读取 cameras.json（相机暗角真值参数表，事件变更作用于该表）。"""
    data_dir = Path(data_dir)
    path = data_dir / "cameras.json"
    if not path.exists():
        return {}
    doc = _read_json(path)
    return doc.get("cameras", {})


def _manifest_entries(data_dir: Path) -> List[Dict[str, Any]]:
    manifest_path = data_dir / "dataset.json"
    if manifest_path.exists():
        return _read_json(manifest_path).get("frames", [])
    entries = []
    for param_path in sorted((data_dir / "frames").glob("frame_*.json")):
        doc = _read_json(param_path)
        entries.append({"frame_id": doc.get("frame_id", param_path.stem),
                        "params": str(Path("frames") / param_path.name)})
    return entries


def validate_and_load(data_dir: str | Path, cfg: Config,
                     emit: Optional[Callable[[InputError], None]] = None
                     ) -> tuple[List[FrameInput], List[InputError]]:
    """校验并加载整个序列。返回 (合法帧列表, 输入错误列表)。"""
    data_dir = Path(data_dir)
    in_cfg = cfg.section("input")
    expected_w = int(in_cfg["expected_width"])
    expected_h = int(in_cfg["expected_height"])
    start_no = int(in_cfg.get("start_frame_no", 0))
    margin = float(in_cfg.get("point_coord_margin_px", 0.0))
    check_continuity = bool(in_cfg.get("require_continuous_frame_no", True))

    frames: List[FrameInput] = []
    errors: List[InputError] = []

    def report(err: InputError) -> None:
        errors.append(err)
        if emit is not None:
            emit(err)

    entries = _manifest_entries(data_dir)
    for index, entry in enumerate(entries):
        frame_id = entry.get("frame_id") or Path(entry["params"]).stem
        params_path = data_dir / entry["params"]
        if not params_path.exists():
            report(InputError("E_INPUT", "params_missing",
                             f"随帧参数文件不存在: {entry['params']}", frame_id=frame_id))
            continue
        try:
            params = _read_json(params_path)
        except (json.JSONDecodeError, OSError) as exc:
            report(InputError("E_INPUT", "params_bad_json", f"参数文件解析失败: {exc}",
                             frame_id=frame_id))
            continue

        declared_no = int(params.get("frame_no", index))
        if check_continuity:
            expected_no = start_no + index
            if declared_no != expected_no:
                report(InputError(
                    "E_INPUT", "frame_no_gap",
                    f"帧号不连续: 期望 frame_no={expected_no}, 实际 frame_no={declared_no}",
                    frame_id=frame_id, frame_no=declared_no))
                continue

        image_rel = params.get("image", f"frames/{frame_id}.png")
        image_path = data_dir / image_rel
        if not image_path.exists():
            report(InputError("E_INPUT", "missing_image",
                             f"帧图像文件缺失: {image_rel}",
                             frame_id=frame_id, frame_no=declared_no))
            continue
        try:
            with Image.open(image_path) as opened:
                image = np.asarray(opened.convert("L"), dtype=np.uint8)
                actual_w, actual_h = opened.size
        except (OSError, ValueError) as exc:
            report(InputError("E_INPUT", "image_unreadable", f"图像无法读取: {exc}",
                             frame_id=frame_id, frame_no=declared_no))
            continue

        if (actual_w, actual_h) != (expected_w, expected_h) or image.shape != (expected_h, expected_w):
            report(InputError(
                "E_INPUT", "size_mismatch",
                f"帧尺寸不一致: 期望 {expected_w}x{expected_h}, 实际 {actual_w}x{actual_h}",
                frame_id=frame_id, frame_no=declared_no))
            continue

        points = params.get("calibration_points", [])
        bad_point = None
        for point in points:
            px, py = float(point["x"]), float(point["y"])
            if not (np.isfinite(px) and np.isfinite(py)):
                bad_point = (point.get("id", "?"), px, py, "坐标非数值")
                break
            if not (-margin <= px <= expected_w + margin and -margin <= py <= expected_h + margin):
                bad_point = (point.get("id", "?"), px, py,
                             f"坐标越界, 允许范围 x=[0,{expected_w}], y=[0,{expected_h}]")
                break
        if bad_point is not None:
            point_id, px, py, reason = bad_point
            report(InputError("E_INPUT", "point_out_of_range",
                              f"标定测量点 {point_id} ({px:.2f},{py:.2f}) {reason}",
                              frame_id=frame_id, frame_no=declared_no, point_id=str(point_id)))
            continue

        contours_rel = params.get("truth_contours", f"truth/contours/{frame_id}.json")
        contours_path = data_dir / contours_rel
        try:
            contours = _read_json(contours_path) if contours_path.exists() else {"particles": []}
        except (json.JSONDecodeError, OSError) as exc:
            report(InputError("E_INPUT", "contours_bad_json", f"轮廓真值解析失败: {exc}",
                             frame_id=frame_id, frame_no=declared_no))
            continue

        frames.append(FrameInput(
            index=index, frame_id=frame_id, frame_no=declared_no,
            camera_id=str(params.get("camera_id", "cam_main")),
            image=image, params=params, points=list(points),
            contours=contours, data_dir=data_dir))

    return frames, errors


def emit_stderr(err: InputError) -> None:
    """默认错误输出：写入 stderr，行首固定 E_INPUT。"""
    import sys
    print(err.stderr_line(), file=sys.stderr, flush=True)
