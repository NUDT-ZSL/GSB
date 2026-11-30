from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .util import normalize, read_json, sha256_of


E_DET_MISSING_FIELD = "E_DET_MISSING_FIELD"
E_FEATURE_DIM_MISMATCH = "E_FEATURE_DIM_MISMATCH"
E_BOUNDARY_FRAME_CONFLICT = "E_BOUNDARY_FRAME_CONFLICT"
E_FRAME_MISSING_FIELD = "E_FRAME_MISSING_FIELD"
E_SHOT_FILE_MISSING = "E_SHOT_FILE_MISSING"
E_SHOT_JSON_INVALID = "E_SHOT_JSON_INVALID"
E_LIBRARY_INVALID = "E_LIBRARY_INVALID"
E_DET_DUPLICATE_ID = "E_DET_DUPLICATE_ID"


ERROR_MESSAGES = {
    E_DET_MISSING_FIELD: "检测候选缺少关键字段或字段格式非法，镜头已跳过",
    E_FEATURE_DIM_MISMATCH: "检测外观特征维度与外观特征库不一致，镜头已跳过",
    E_BOUNDARY_FRAME_CONFLICT: "镜头边界与帧序列归属矛盾，镜头已跳过",
    E_FRAME_MISSING_FIELD: "帧记录缺少关键字段，镜头已跳过",
    E_SHOT_FILE_MISSING: "镜头文件不存在，镜头已跳过",
    E_SHOT_JSON_INVALID: "镜头 JSON 无法解析，镜头已跳过",
    E_LIBRARY_INVALID: "外观特征库格式非法，无法引用主体特征",
    E_DET_DUPLICATE_ID: "检测候选 ID 重复，镜头已跳过",
}


@dataclass
class ShotData:
    boundary: dict[str, Any]
    payload: dict[str, Any]
    frames: list[dict[str, Any]]
    signature: str

    @property
    def shot_id(self) -> str:
        return str(self.boundary["shot_id"])

    @property
    def width(self) -> float:
        return float(self.payload.get("frame_width", 1))

    @property
    def height(self) -> float:
        return float(self.payload.get("frame_height", 1))


@dataclass
class Dataset:
    root: Path
    manifest: dict[str, Any]
    library: dict[str, Any]
    boundaries: list[dict[str, Any]]
    shots: dict[str, ShotData]
    skipped_shots: list[dict[str, Any]] = field(default_factory=list)
    subjects: list[dict[str, Any]] = field(default_factory=list)
    library_signature: str = ""
    boundary_signature: str = ""

    @property
    def feature_dim(self) -> int:
        return int(self.library.get("feature_dim", 0))

    @property
    def library_version(self) -> str:
        return str(self.library.get("version", "unknown"))

    @property
    def boundary_version(self) -> str:
        return str(self.manifest.get("boundary_version", "unknown"))

    def candidates(self) -> list[dict[str, Any]]:
        return [
            candidate
            for shot in self.shots.values()
            for frame in shot.frames
            for candidate in frame["candidates"]
        ]


def _error(
    code: str,
    shot_id: str | None,
    reason: str,
    details: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "shot_id": shot_id,
        "reason": reason,
        "message": ERROR_MESSAGES.get(code, reason),
        "severity": "error",
        "skipped": True,
        "details": details or [],
    }


class DatasetLoader:
    def __init__(self, data_dir: str | Path):
        self.root = Path(data_dir).resolve()

    def _shot_files(self, boundaries: list[dict[str, Any]]) -> dict[str, Path]:
        manifest_path = self.root / "manifest.json"
        try:
            manifest = read_json(manifest_path) if manifest_path.exists() else {}
        except (OSError, ValueError):
            manifest = {}
        mapping = manifest.get("shot_files", {})
        result: dict[str, Path] = {}
        for boundary in boundaries:
            shot_id = str(boundary.get("shot_id", ""))
            relative = mapping.get(shot_id)
            if relative:
                result[shot_id] = self.root / relative
            else:
                candidates = sorted((self.root / "shots").glob(f"*{shot_id}*.json"))
                if candidates:
                    result[shot_id] = candidates[0]
        return result

    def load(self) -> Dataset:
        manifest_path = self.root / "manifest.json"
        library_path = self.root / "library.json"
        boundary_path = self.root / "boundaries.json"
        try:
            manifest = read_json(manifest_path) if manifest_path.exists() else {}
        except (OSError, ValueError):
            manifest = {}
        if not library_path.exists() or not boundary_path.exists():
            raise FileNotFoundError("library.json and boundaries.json are required")

        library = read_json(library_path)
        boundary_document = read_json(boundary_path)
        boundaries = sorted(
            list(boundary_document.get("shots", [])),
            key=lambda item: (
                _safe_int(item.get("order")),
                str(item.get("shot_id", "")),
            ),
        )
        errors = self._validate_library(library)
        subjects = list(library.get("subjects", []))
        feature_dim = int(library.get("feature_dim", 0))
        library_matrix: np.ndarray | None = None
        if not errors:
            library_matrix = np.stack(
                [normalize(subject.get("feature", [])) for subject in subjects]
            )

        shots: dict[str, ShotData] = {}
        skipped: list[dict[str, Any]] = []
        seen_boundary_ids: set[str] = set()
        seen_orders: set[int] = set()
        shot_files = self._shot_files(boundaries)

        for boundary in boundaries:
            shot_id = str(boundary.get("shot_id", ""))
            reasons: list[str] = []
            if shot_id in seen_boundary_ids:
                reasons.append(f"重复的镜头 ID: {shot_id}")
            seen_boundary_ids.add(shot_id)
            order = _safe_int(boundary.get("order"))
            if order in seen_orders:
                reasons.append(f"重复的镜头顺序号: {order}")
            seen_orders.add(order)
            if not self._boundary_self_consistent(boundary):
                reasons.append("边界起止帧或起止时间不合法")
            if reasons:
                skipped.append(
                    _error(E_BOUNDARY_FRAME_CONFLICT, shot_id or None, "；".join(reasons))
                )
                continue
            if errors:
                skipped.append(
                    _error(
                        E_LIBRARY_INVALID,
                        shot_id,
                        "; ".join(error["reason"] for error in errors),
                    )
                )
                continue

            shot_path = shot_files.get(shot_id)
            if shot_path is None or not shot_path.exists():
                skipped.append(
                    _error(
                        E_SHOT_FILE_MISSING,
                        shot_id,
                        f"未找到 {shot_id} 对应的镜头文件",
                    )
                )
                continue
            try:
                payload = read_json(shot_path)
            except Exception as exc:  # JSON syntax and I/O are both recoverable here.
                skipped.append(
                    _error(E_SHOT_JSON_INVALID, shot_id, f"读取失败: {exc}")
                )
                continue

            try:
                validation_error = self._validate_shot(
                    shot_id, boundary, payload, feature_dim
                )
            except Exception as exc:
                skipped.append(
                    _error(
                        E_FRAME_MISSING_FIELD,
                        shot_id,
                        f"镜头结构校验失败: {exc}",
                    )
                )
                continue
            if validation_error:
                skipped.append(validation_error)
                continue
            frames = copy_frames(payload["frames"])
            for frame in frames:
                for candidate in frame["candidates"]:
                    candidate["feature"] = [float(value) for value in candidate["feature"]]
                    candidate["bbox"] = [float(value) for value in candidate["bbox"]]
                    candidate["score"] = float(candidate["score"])
                    scores = library_matrix @ normalize(candidate["feature"])
                    ranking = np.argsort(-scores)
                    candidate["initial_subject"] = subjects[int(ranking[0])]["subject_id"]
                    candidate["initial_similarity"] = round(float(scores[ranking[0]]), 6)
                    candidate["initial_candidates"] = [
                        {
                            "subject_id": subjects[int(index)]["subject_id"],
                            "similarity": round(float(scores[int(index)]), 6),
                        }
                        for index in ranking[:3]
                    ]
            signature = sha256_of(payload)
            shots[shot_id] = ShotData(boundary, payload, frames, signature)

        known_files = {path.resolve() for path in shot_files.values() if path.exists()}
        for path in sorted((self.root / "shots").glob("*.json")):
            if path.resolve() not in known_files:
                skipped.append(
                    _error(
                        E_BOUNDARY_FRAME_CONFLICT,
                        path.stem,
                        f"帧文件 {path.name} 未在镜头边界清单中登记",
                    )
                )

        manifest = dict(manifest)
        if boundary_document.get("version"):
            manifest["boundary_version"] = boundary_document["version"]
        return Dataset(
            root=self.root,
            manifest=manifest,
            library=library,
            boundaries=boundaries,
            shots=shots,
            skipped_shots=skipped,
            subjects=subjects,
            library_signature=sha256_of(library),
            boundary_signature=sha256_of(boundary_document),
        )

    @staticmethod
    def _validate_library(library: dict[str, Any]) -> list[dict[str, Any]]:
        errors: list[dict[str, Any]] = []
        subjects = library.get("subjects")
        dim = library.get("feature_dim")
        if not isinstance(subjects, list) or not subjects or not isinstance(dim, int):
            return [_error(E_LIBRARY_INVALID, None, "特征库缺少 subjects 或 feature_dim")]
        seen: set[str] = set()
        for subject in subjects:
            subject_id = subject.get("subject_id")
            feature = subject.get("feature")
            if not subject_id or subject_id in seen:
                errors.append(
                    _error(E_LIBRARY_INVALID, None, "特征库主体 ID 缺失或重复")
                )
                break
            seen.add(subject_id)
            if not isinstance(feature, list) or len(feature) != dim:
                errors.append(
                    _error(
                        E_LIBRARY_INVALID,
                        None,
                        f"主体 {subject_id} 的特征维度与声明维度 {dim} 不一致",
                    )
                )
                break
        return errors

    @staticmethod
    def _boundary_self_consistent(boundary: dict[str, Any]) -> bool:
        try:
            start = int(boundary["start_global_frame"])
            end = int(boundary["end_global_frame"])
            start_time = float(boundary["start_time"])
            end_time = float(boundary["end_time"])
        except (KeyError, TypeError, ValueError):
            return False
        return (
            start <= end
            and start_time <= end_time
            and math.isfinite(start_time)
            and math.isfinite(end_time)
        )

    def _validate_shot(
        self,
        shot_id: str,
        boundary: dict[str, Any],
        payload: dict[str, Any],
        feature_dim: int,
    ) -> dict[str, Any] | None:
        if payload.get("shot_id") != shot_id:
            return _error(
                E_BOUNDARY_FRAME_CONFLICT,
                shot_id,
                f"镜头文件声明 shot_id={payload.get('shot_id')!r}，边界清单为 {shot_id!r}",
            )
        frames = payload.get("frames")
        if not isinstance(frames, list):
            return _error(E_FRAME_MISSING_FIELD, shot_id, "镜头缺少 frames 数组")
        start = int(boundary["start_global_frame"])
        end = int(boundary["end_global_frame"])
        expected_count = end - start + 1
        if len(frames) != expected_count:
            return _error(
                E_BOUNDARY_FRAME_CONFLICT,
                shot_id,
                f"边界声明 {expected_count} 帧，镜头文件实际 {len(frames)} 帧",
            )
        seen_candidates: set[str] = set()
        for local_index, frame in enumerate(frames):
            frame_id = frame.get("frame_id", f"{shot_id}#{local_index}")
            required_frame = {"frame_index", "global_frame_index", "timestamp", "candidates"}
            missing_frame = required_frame.difference(frame)
            if missing_frame:
                return _error(
                    E_FRAME_MISSING_FIELD,
                    shot_id,
                    f"帧 {frame_id} 缺少字段: {', '.join(sorted(missing_frame))}",
                )
            if frame.get("shot_id", shot_id) != shot_id:
                return _error(
                    E_BOUNDARY_FRAME_CONFLICT,
                    shot_id,
                    f"帧 {frame_id} 的 shot_id 与所在镜头不一致",
                )
            if int(frame["frame_index"]) != local_index:
                return _error(
                    E_BOUNDARY_FRAME_CONFLICT,
                    shot_id,
                    f"帧 {frame_id} 的局部帧号 {frame['frame_index']} 不连续",
                )
            global_index = int(frame["global_frame_index"])
            if global_index != start + local_index:
                return _error(
                    E_BOUNDARY_FRAME_CONFLICT,
                    shot_id,
                    f"帧 {frame_id} 的全局帧号 {global_index} 超出/偏离边界 "
                    f"[{start}, {end}]",
                )
            candidates = frame.get("candidates")
            if not isinstance(candidates, list):
                return _error(
                    E_FRAME_MISSING_FIELD,
                    shot_id,
                    f"帧 {frame_id} 的 candidates 不是数组",
                )
            for candidate in candidates:
                candidate_id = candidate.get("candidate_id", "<unknown>")
                required = {"candidate_id", "bbox", "score", "feature"}
                missing = required.difference(candidate)
                if missing:
                    return _error(
                        E_DET_MISSING_FIELD,
                        shot_id,
                        f"候选 {candidate_id} 缺少字段: {', '.join(sorted(missing))}",
                        [f"frame={frame_id}"],
                    )
                if not isinstance(candidate_id, str) or not candidate_id.strip():
                    return _error(
                        E_DET_MISSING_FIELD,
                        shot_id,
                        "候选 candidate_id 必须是非空字符串",
                    )
                if candidate_id in seen_candidates:
                    return _error(
                        E_DET_DUPLICATE_ID,
                        shot_id,
                        f"候选 ID 重复: {candidate_id}",
                    )
                seen_candidates.add(candidate_id)
                bbox = candidate["bbox"]
                if not isinstance(bbox, list) or len(bbox) != 4:
                    return _error(
                        E_DET_MISSING_FIELD,
                        shot_id,
                        f"候选 {candidate_id} 的 bbox 必须是长度为 4 的数组",
                    )
                try:
                    bbox_values = [float(value) for value in bbox]
                    score = float(candidate["score"])
                except (TypeError, ValueError):
                    return _error(
                        E_DET_MISSING_FIELD,
                        shot_id,
                        f"候选 {candidate_id} 的 bbox/score 含非数值",
                    )
                if (
                    not all(np.isfinite(bbox_values))
                    or bbox_values[2] <= 0
                    or bbox_values[3] <= 0
                    or not math.isfinite(score)
                    or score < 0
                    or score > 1
                ):
                    return _error(
                        E_DET_MISSING_FIELD,
                        shot_id,
                        f"候选 {candidate_id} 的 bbox 宽高必须为正，score 必须在 [0,1]",
                    )
                feature = candidate["feature"]
                if not isinstance(feature, list) or len(feature) != feature_dim:
                    actual = len(feature) if isinstance(feature, list) else "非数组"
                    return _error(
                        E_FEATURE_DIM_MISMATCH,
                        shot_id,
                        f"候选 {candidate_id} 特征维度 {actual}，特征库要求 {feature_dim}",
                        [f"frame={frame_id}"],
                    )
                try:
                    feature_values = [float(value) for value in feature]
                except (TypeError, ValueError):
                    return _error(
                        E_FEATURE_DIM_MISMATCH,
                        shot_id,
                        f"候选 {candidate_id} 的特征含非数值",
                    )
                if not all(np.isfinite(feature_values)):
                    return _error(
                        E_FEATURE_DIM_MISMATCH,
                        shot_id,
                        f"候选 {candidate_id} 的特征含 NaN/Inf",
                    )
        return None


def copy_frames(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    copied: list[dict[str, Any]] = []
    for frame in frames:
        current = dict(frame)
        current["candidates"] = [dict(candidate) for candidate in frame["candidates"]]
        copied.append(current)
    return copied


def _safe_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0

