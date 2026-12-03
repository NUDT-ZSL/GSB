"""Persistence for dataset bundles and the persisted completion-segment index."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import numpy as np

from .config import DATASETS_DIR, INDEX_PATH, RECORDS_DIR, OUTPUTS_DIR, ensure_dirs
from .errors import E_DATASET_NOT_FOUND, E_SEGMENT_NOT_FOUND, BusinessError

_INDEX_LOCK = threading.Lock()


class IndexStore:
    """JSON-file backed segment index with atomic updates."""

    def __init__(self, path: Path | str = INDEX_PATH) -> None:
        self.path = Path(path)
        ensure_dirs()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _read_raw(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "segments": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise BusinessError(
                "INDEX_CORRUPT",
                f"补全段索引文件损坏: {self.path}",
                http_status=500,
                details={"error": str(exc)},
            ) from exc
        data.setdefault("version", 1)
        data.setdefault("segments", {})
        return data

    def load(self) -> dict[str, Any]:
        with _INDEX_LOCK:
            return self._read_raw()

    def all_records(self, dataset_id: str | None = None) -> list[dict[str, Any]]:
        data = self.load()
        records = list(data["segments"].values())
        if dataset_id is not None:
            records = [r for r in records if r.get("dataset_id") == dataset_id]
        records.sort(key=lambda r: (r.get("dataset_id", ""), r.get("start_frame", 0)))
        return records

    def get(self, segment_id: str) -> dict[str, Any]:
        data = self.load()
        record = data["segments"].get(segment_id)
        if record is None:
            raise BusinessError(
                E_SEGMENT_NOT_FOUND,
                f"索引中不存在补全段 {segment_id}",
                http_status=404,
                details={"segment_id": segment_id, "index_path": str(self.path)},
            )
        return record

    def upsert(self, record: dict[str, Any]) -> None:
        segment_id = record["segment_id"]
        with _INDEX_LOCK:
            data = self._read_raw()
            data["segments"][segment_id] = record
            self._write_atomic(data)

    def query_by_time(
        self,
        time_sec: float | None = None,
        frame: int | None = None,
        dataset_id: str | None = None,
    ) -> list[dict[str, Any]]:
        matches: list[dict[str, Any]] = []
        for record in self.all_records(dataset_id=dataset_id):
            video = record.get("video", {})
            fps = float(video.get("fps", 10.0))
            interval = record.get("original_interval", {})
            start_frame = int(interval["start_frame"])
            end_frame = int(interval["end_frame"])
            if frame is not None:
                if start_frame <= int(frame) <= end_frame:
                    matches.append(record)
            if time_sec is not None:
                target_frame = float(time_sec) * fps
                if start_frame - 0.5 <= target_frame <= end_frame + 0.5:
                    matches.append(record)
        # Deduplicate while preserving order.
        seen: set[str] = set()
        unique: list[dict[str, Any]] = []
        for record in matches:
            if record["segment_id"] not in seen:
                seen.add(record["segment_id"])
                unique.append(record)
        return unique

    def _write_atomic(self, data: dict[str, Any]) -> None:
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.path)


def dataset_directory(dataset_id: str) -> Path:
    path = DATASETS_DIR / dataset_id
    if not (path / "meta.json").exists():
        raise BusinessError(
            E_DATASET_NOT_FOUND,
            f"数据集 {dataset_id} 不存在或尚未生成",
            http_status=404,
            details={"dataset_id": dataset_id, "expected_dir": str(path)},
        )
    return path


def load_dataset_bundle(dataset_id: str) -> tuple[dict[str, Any], np.ndarray, np.ndarray]:
    directory = dataset_directory(dataset_id)
    meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
    frames = np.load(directory / "frames.npy")
    mask = np.load(directory / "mask.npy")
    return meta, frames, mask


def save_segment_artifacts(
    segment_id: str, record: dict[str, Any], completed: np.ndarray
) -> dict[str, str]:
    ensure_dirs()
    record_path = RECORDS_DIR / f"{segment_id}.json"
    frames_path = OUTPUTS_DIR / f"{segment_id}_completed.npy"
    record_path.write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    np.save(frames_path, np.asarray(completed, dtype=np.uint8))
    return {
        "record_json": str(record_path.relative_to(Path.cwd())) if Path.cwd() in record_path.parents else str(record_path),
        "completed_frames_npy": str(frames_path.relative_to(Path.cwd())) if Path.cwd() in frames_path.parents else str(frames_path),
    }


def load_completed_frames(segment_id: str) -> np.ndarray:
    path = OUTPUTS_DIR / f"{segment_id}_completed.npy"
    if not path.exists():
        raise BusinessError(
            E_SEGMENT_NOT_FOUND,
            f"补全帧产物缺失: {path}",
            http_status=404,
            details={"segment_id": segment_id, "path": str(path)},
        )
    return np.load(path)
