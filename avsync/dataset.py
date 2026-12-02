from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .util import read_json, read_jsonl


@dataclass
class Dataset:
    root: Path
    manifest_path: Path
    manifest: dict[str, Any]
    frames: dict[str, list[dict[str, Any]]]
    audio_annotations: list[dict[str, Any]]
    clapper_truth: list[dict[str, Any]]

    @property
    def segments(self) -> list[dict[str, Any]]:
        return list(self.manifest["segments"])

    @property
    def cameras(self) -> list[dict[str, Any]]:
        return list(self.manifest["cameras"])

    @property
    def tracks(self) -> list[dict[str, Any]]:
        return list(self.manifest["audio_tracks"])

    def camera_path(self, camera_id: str) -> Path:
        row = next(camera for camera in self.cameras if camera["id"] == camera_id)
        return self.root / row["frame_metadata"]

    def track_path(self, track_id: str) -> Path:
        row = next(track for track in self.tracks if track["id"] == track_id)
        return self.root / row["file"]

    def load_wav(self, track_id: str) -> tuple[np.ndarray, int]:
        path = self.track_path(track_id)
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            sample_width = handle.getsampwidth()
            sample_rate = handle.getframerate()
            frame_count = handle.getnframes()
            raw = handle.readframes(frame_count)
        if sample_width != 2:
            raise ValueError(f"{path}: expected 16-bit PCM, got {sample_width * 8}-bit")
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float64)
        if channels > 1:
            samples = samples.reshape(-1, channels).mean(axis=1)
        return samples, sample_rate

    def file_paths(self) -> list[Path]:
        paths = [self.camera_path(camera["id"]) for camera in self.cameras]
        paths.extend(self.track_path(track["id"]) for track in self.tracks)
        annotations = self.manifest.get("annotations", {})
        for value in annotations.values():
            candidate = self.root / value
            if candidate.exists():
                paths.append(candidate)
        return paths

    def media_paths(self) -> list[Path]:
        paths = [self.camera_path(camera["id"]) for camera in self.cameras]
        paths.extend(self.track_path(track["id"]) for track in self.tracks)
        return paths


def load_dataset(data_dir: str | Path) -> Dataset:
    root = Path(data_dir)
    manifest_path = root / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"dataset manifest not found: {manifest_path}")
    manifest = read_json(manifest_path)
    if manifest.get("schema") != "multicamera_show_dataset":
        raise ValueError(f"{manifest_path}: unexpected dataset schema")
    if manifest.get("unit") != "millisecond":
        raise ValueError(f"{manifest_path}: expected millisecond unified timebase")

    frames: dict[str, list[dict[str, Any]]] = {}
    for camera in manifest["cameras"]:
        frame_path = root / camera["frame_metadata"]
        frames[camera["id"]] = read_jsonl(frame_path)

    annotations = manifest.get("annotations", {})
    audio_annotations_path = root / annotations["audio_beats"]
    audio_annotations = read_json(audio_annotations_path).get("beats", [])
    clapper_path = root / annotations.get("clapper_truth", "")
    clapper_truth = (
        read_json(clapper_path).get("events", []) if clapper_path.exists() else []
    )
    return Dataset(
        root=root,
        manifest_path=manifest_path,
        manifest=manifest,
        frames=frames,
        audio_annotations=audio_annotations,
        clapper_truth=clapper_truth,
    )


def effective_starts(
    dataset: Dataset,
    overrides: dict[str, float] | None = None,
) -> dict[str, float]:
    starts = {
        camera["id"]: float(camera["start_ms"]) for camera in dataset.cameras
    }
    starts.update(
        {track["id"]: float(track["start_ms"]) for track in dataset.tracks}
    )
    if overrides:
        for source, value in overrides.items():
            if source not in starts:
                raise KeyError(f"unknown revision source: {source}")
            starts[source] = float(value)
    return starts

