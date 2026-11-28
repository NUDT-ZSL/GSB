"""Crash-safe, versioned frame snapshots."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

import numpy as np

from .artifacts import result_arrays
from .config import PIPELINE_VERSION, SNAPSHOT_VERSION, canonical_json
from .errors import TaaError
from .pipeline import write_json


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fsync_directory(path: Path) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class SnapshotStore:
    """Per-frame snapshots committed by an atomically replaced manifest."""

    def __init__(
        self,
        run_root: str | Path,
        scene_signature: str,
        config_hash: str,
    ) -> None:
        self.run_root = Path(run_root)
        self.root = self.run_root / "snapshot"
        self.frames_dir = self.root / "frames"
        self.manifest_path = self.root / "manifest.json"
        self.scene_signature = scene_signature
        self.config_hash = config_hash
        self.manifest: dict[str, Any] = {}
        self.recovery: dict[str, Any] = {"status": "fresh", "invalidated_reason": None}

    def _fresh_manifest(self) -> dict[str, Any]:
        return {
            "snapshot_version": SNAPSHOT_VERSION,
            "pipeline_version": PIPELINE_VERSION,
            "scene_signature": self.scene_signature,
            "config_hash": self.config_hash,
            "status": "active",
            "last_committed": -1,
            "next_frame": 0,
            "frames": [],
            "updated_at": time.time(),
        }

    def _invalidate(self, reason: str, old_manifest: dict[str, Any] | None = None) -> None:
        invalidation = {
            "status": "invalidated",
            "reason": reason,
            "at": time.time(),
            "expected": {
                "snapshot_version": SNAPSHOT_VERSION,
                "pipeline_version": PIPELINE_VERSION,
                "scene_signature": self.scene_signature,
                "config_hash": self.config_hash,
            },
            "found": old_manifest,
        }
        if self.root.exists():
            write_json(self.run_root / "snapshot_invalidation.json", invalidation)
            shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        self.manifest = self._fresh_manifest()
        self._write_manifest()
        self.recovery = {
            "status": "invalidated",
            "invalidated_reason": reason,
            "found": old_manifest,
        }

    def open(self) -> dict[str, Any]:
        self.root.mkdir(parents=True, exist_ok=True)
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        if not self.manifest_path.exists():
            if any(self.frames_dir.iterdir()):
                self._invalidate("snapshot manifest missing; uncommitted frame directories discarded")
            else:
                self.manifest = self._fresh_manifest()
                self._write_manifest()
            return self.recovery
        try:
            manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self._invalidate(f"snapshot manifest is unreadable: {exc}")
            return self.recovery
        if not isinstance(manifest, dict):
            self._invalidate("snapshot manifest root is not an object", manifest)
            return self.recovery
        mismatch: str | None = None
        if manifest.get("snapshot_version") != SNAPSHOT_VERSION:
            mismatch = (
                f"snapshot version changed: {manifest.get('snapshot_version')} != {SNAPSHOT_VERSION}"
            )
        elif manifest.get("pipeline_version") != PIPELINE_VERSION:
            mismatch = (
                f"pipeline version changed: {manifest.get('pipeline_version')} != {PIPELINE_VERSION}"
            )
        elif manifest.get("scene_signature") != self.scene_signature:
            mismatch = "scene signature changed"
        elif manifest.get("config_hash") != self.config_hash:
            mismatch = "processing configuration changed"
        if mismatch is not None:
            self._invalidate(mismatch, manifest)
            return self.recovery

        entries = manifest.get("frames")
        last = manifest.get("last_committed")
        next_frame = manifest.get("next_frame")
        if not isinstance(entries, list) or not isinstance(last, int) or not isinstance(next_frame, int):
            self._invalidate("snapshot manifest has invalid counters", manifest)
            return self.recovery
        if next_frame != last + 1 or [entry.get("frame") for entry in entries] != list(range(last + 1)):
            self._invalidate("snapshot manifest is not a contiguous committed frame sequence", manifest)
            return self.recovery
        for entry in entries:
            frame = int(entry["frame"])
            frame_dir = self.frames_dir / f"{frame:06d}"
            checksums = entry.get("checksums")
            if not frame_dir.is_dir() or not isinstance(checksums, dict):
                self._invalidate(f"committed frame {frame} is incomplete", manifest)
                return self.recovery
            for name, expected in checksums.items():
                path = frame_dir / name
                if not path.exists() or sha256_file(path) != expected:
                    self._invalidate(f"committed frame {frame} checksum mismatch for {name}", manifest)
                    return self.recovery
        committed = {int(entry["frame"]) for entry in entries}
        for child in list(self.frames_dir.iterdir()):
            if child.name.startswith(".staging-"):
                shutil.rmtree(child, ignore_errors=True)
                continue
            try:
                index = int(child.name)
            except ValueError:
                shutil.rmtree(child, ignore_errors=True)
                continue
            if index not in committed:
                shutil.rmtree(child, ignore_errors=True)
        self.manifest = manifest
        self.recovery = {
            "status": "resumed",
            "invalidated_reason": None,
            "last_committed": last,
            "next_frame": next_frame,
        }
        return self.recovery

    @property
    def next_frame(self) -> int:
        return int(self.manifest.get("next_frame", 0))

    @property
    def last_committed(self) -> int:
        return int(self.manifest.get("last_committed", -1))

    @property
    def complete(self) -> bool:
        return self.manifest.get("status") == "complete"

    def _write_manifest(self) -> None:
        self.manifest["updated_at"] = time.time()
        temp = self.root / ".manifest.tmp"
        payload = json.dumps(self.manifest, indent=2, ensure_ascii=False) + "\n"
        with temp.open("w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, self.manifest_path)
        _fsync_directory(self.root)

    def commit_frame(self, frame: int, result: dict[str, Any]) -> None:
        if frame != self.next_frame:
            raise TaaError(
                "E_METADATA",
                f"snapshot commit order error: got frame {frame}, expected {self.next_frame}",
                frame=frame,
                path=str(self.root),
            )
        staging = self.frames_dir / f".staging-{frame:06d}-{os.getpid()}-{time.time_ns()}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        for name, array in result_arrays(result).items():
            np.save(staging / name, np.asarray(array))
        write_json(staging / "quality.json", result["quality"])
        write_json(staging / "ghost_list.json", result["ghost_list"])
        write_json(
            staging / "result.json",
            {
                "frame": frame,
                "reset": bool(result["reset"]),
                "motion_convention": "current_to_previous_pixel_displacement",
            },
        )
        checksums = {
            path.name: sha256_file(path)
            for path in sorted(staging.iterdir())
            if path.is_file()
        }
        target = self.frames_dir / f"{frame:06d}"
        if target.exists():
            shutil.rmtree(target)
        os.replace(staging, target)
        _fsync_directory(self.frames_dir)

        entry = {
            "frame": frame,
            "path": f"frames/{frame:06d}",
            "checksums": checksums,
            "quality_pass": bool(result["quality"]["pass"]),
        }
        self.manifest["frames"].append(entry)
        self.manifest["last_committed"] = frame
        self.manifest["next_frame"] = frame + 1
        self.manifest["status"] = "active"
        self._write_manifest()

    def mark_complete(self) -> None:
        self.manifest["status"] = "complete"
        self._write_manifest()

    def load_array(self, frame: int, name: str) -> np.ndarray:
        if frame > self.last_committed:
            raise TaaError(
                "E_METADATA",
                f"requested uncommitted snapshot frame {frame}",
                frame=frame,
                path=str(self.frames_dir / f"{frame:06d}" / name),
            )
        path = self.frames_dir / f"{frame:06d}" / name
        try:
            return np.load(path, allow_pickle=False)
        except FileNotFoundError as exc:
            raise TaaError(
                "E_METADATA",
                f"snapshot frame file is missing: {name}",
                frame=frame,
                path=str(path),
            ) from exc

    def read_json(self, frame: int, name: str) -> dict[str, Any]:
        path = self.frames_dir / f"{frame:06d}" / name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise TaaError(
                "E_METADATA",
                f"snapshot frame JSON is missing: {name}",
                frame=frame,
                path=str(path),
            ) from exc
        return data

    def entries(self) -> list[dict[str, Any]]:
        return list(self.manifest.get("frames", []))

    def materialize(self, output_frames: str | Path) -> None:
        target_root = Path(output_frames)
        if target_root.exists():
            shutil.rmtree(target_root)
        target_root.mkdir(parents=True)
        for entry in self.entries():
            frame = int(entry["frame"])
            source = self.frames_dir / f"{frame:06d}"
            target = target_root / f"{frame:06d}"
            shutil.copytree(source, target)


def config_hash(config: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(config).encode("utf-8")).hexdigest()
