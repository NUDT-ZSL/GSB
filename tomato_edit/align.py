"""Timestamp alignment, split crops and editability screening."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .io import (
    ensure_dir,
    hash_paths,
    list_relative_files,
    read_json,
    read_png,
    read_text,
    sha256_file,
    write_json,
    write_png,
)
from .masks import bbox


@dataclass
class AlignmentEntry:
    source_index: int
    frame_id: str
    timestamp: float | None
    sync_marker: str | None
    instruction: str | None
    instruction_timestamp: float | None
    instruction_text: str | None
    frame_path: Path | None
    mask_path: Path | None
    sync_ok: bool = False
    editable: bool = True
    reasons: list[str] = field(default_factory=list)
    frame_number: int = 0

    def as_dict(self, data_root: Path) -> dict[str, Any]:
        return {
            "frame_number": self.frame_number,
            "frame_id": self.frame_id,
            "source_index": self.source_index,
            "timestamp": None
            if self.timestamp is None
            else round(float(self.timestamp), 6),
            "sync_marker": self.sync_marker,
            "sync_ok": bool(self.sync_ok),
            "instruction_timestamp": None
            if self.instruction_timestamp is None
            else round(float(self.instruction_timestamp), 6),
            "instruction": self.instruction_text,
            "frame_file": None
            if self.frame_path is None
            else self.frame_path.relative_to(data_root).as_posix(),
            "mask_file": None
            if self.mask_path is None
            else self.mask_path.relative_to(data_root).as_posix(),
            "status": "ok" if self.editable else "skipped",
            "editable": bool(self.editable),
            "reasons": list(self.reasons),
        }


@dataclass
class AlignmentResult:
    data_root: Path
    dataset_name: str
    seed: int
    entries: list[AlignmentEntry]
    dataset_sha256: str
    metadata: dict[str, Any]
    frames_dir: str
    masks_dir: str

    @property
    def editable_entries(self) -> list[AlignmentEntry]:
        return [e for e in self.entries if e.editable]

    def summary(self) -> dict[str, Any]:
        reasons: dict[str, int] = {}
        for entry in self.entries:
            for reason in entry.reasons:
                reasons[reason] = reasons.get(reason, 0) + 1
        return {
            "frames_total": len(self.entries),
            "editable_frames": sum(1 for e in self.entries if e.editable),
            "skipped_frames": sum(1 for e in self.entries if not e.editable),
            "reason_counts": dict(sorted(reasons.items())),
            "sync_mismatch_frames": [
                e.frame_id for e in self.entries if not e.sync_ok
            ],
            "duplicate_timestamps": [
                e.frame_id
                for e in self.entries
                if "duplicate_timestamp" in e.reasons
            ],
            "missing_masks": [
                e.frame_id for e in self.entries if "missing_mask" in e.reasons
            ],
        }


def _read_tsv(path: Path, expected_cols: int, maxsplit: bool = False) -> list[list[str]]:
    rows: list[list[str]] = []
    for raw in read_text(path).splitlines():
        line = raw.strip("\ufeff")
        if not line or line.lstrip().startswith("#"):
            continue
        parts = line.split("\t", expected_cols - 1) if maxsplit else line.split("\t")
        if len(parts) != expected_cols:
            raise ValueError(
                f"{path.name}: expected {expected_cols} tab-separated columns, "
                f"got {len(parts)}: {line!r}"
            )
        rows.append([p.strip() for p in parts])
    return rows


def _resolve_dirs(data_root: Path, metadata: dict[str, Any]) -> tuple[str, str]:
    dirs = metadata.get("directories", {})
    frames_dir = str(dirs.get("frames", "frames"))
    masks_dir = str(dirs.get("masks", "masks"))
    return frames_dir, masks_dir


def _input_hash(data_root: Path, frames_dir: str, masks_dir: str) -> str:
    rel: list[str] = []
    for name in (
        "dataset.json",
        "timestamps.tsv",
        "sync_markers.tsv",
        "instructions.txt",
    ):
        if (data_root / name).is_file():
            rel.append(name)
    rel.extend(
        f"{frames_dir}/{p}"
        for p in list_relative_files(data_root / frames_dir, suffixes=(".png",))
    )
    rel.extend(
        f"{masks_dir}/{p}"
        for p in list_relative_files(data_root / masks_dir, suffixes=(".png",))
    )
    return hash_paths(data_root, rel)


def load_alignment(data_root: str | Path) -> AlignmentResult:
    root = Path(data_root)
    if not root.is_dir():
        raise FileNotFoundError(f"dataset directory not found: {root}")
    metadata: dict[str, Any] = {}
    if (root / "dataset.json").is_file():
        metadata = read_json(root / "dataset.json")
    frames_dir, masks_dir = _resolve_dirs(root, metadata)
    files = metadata.get("files", {}) if metadata else {}
    ts_name = str(files.get("timestamps", "timestamps.tsv"))
    sync_name = str(files.get("sync_markers", "sync_markers.tsv"))
    instr_name = str(files.get("instructions", "instructions.txt"))

    ts_rows = _read_tsv(root / ts_name, 2)
    sync_rows = _read_tsv(root / sync_name, 2) if (root / sync_name).is_file() else []
    instr_rows = _read_tsv(root / instr_name, 3, maxsplit=True)
    sync_map = {fid: marker for fid, marker in sync_rows}
    instr_map: dict[str, tuple[float, str]] = {}
    for fid, ts_text, text in instr_rows:
        try:
            instr_ts = float(ts_text)
        except ValueError as exc:
            raise ValueError(f"bad instruction timestamp for {fid}") from exc
        instr_map[fid] = (instr_ts, text)

    entries: list[AlignmentEntry] = []
    seen_ids: set[str] = set()
    for source_index, (frame_id, ts_text) in enumerate(ts_rows):
        try:
            timestamp = float(ts_text)
        except ValueError as exc:
            raise ValueError(f"bad timestamp for {frame_id}") from exc
        reasons: list[str] = []
        if not math.isfinite(timestamp):
            reasons.append("invalid_timestamp")
        if frame_id in seen_ids:
            reasons.append("duplicate_frame_id")
        seen_ids.add(frame_id)
        frame_path = root / frames_dir / f"{frame_id}.png"
        mask_path = root / masks_dir / f"{frame_id}.png"
        if not frame_path.is_file():
            reasons.append("missing_frame")
        if not mask_path.is_file():
            reasons.append("missing_mask")
        instruction = instr_map.get(frame_id)
        if instruction is None:
            reasons.append("missing_instruction")
        sync_marker = sync_map.get(frame_id)
        instr_ts = instruction[0] if instruction else None
        text = instruction[1] if instruction else None
        sync_ok = (
            sync_marker is not None
            and instr_ts is not None
            and math.isfinite(instr_ts)
            and abs(instr_ts - timestamp) < 1e-9
        )
        entries.append(
            AlignmentEntry(
                source_index=source_index,
                frame_id=frame_id,
                timestamp=timestamp,
                sync_marker=sync_marker,
                instruction=instr_ts,
                instruction_timestamp=instr_ts,
                instruction_text=text,
                frame_path=frame_path if frame_path.is_file() else None,
                mask_path=mask_path if mask_path.is_file() else None,
                sync_ok=sync_ok,
                editable=not reasons,
                reasons=reasons,
            )
        )

    entries.sort(
        key=lambda e: (
            float("inf") if e.timestamp is None else e.timestamp,
            e.source_index,
        )
    )
    previous_ts: float | None = None
    for number, entry in enumerate(entries, start=1):
        entry.frame_number = number
        if previous_ts is not None and entry.timestamp is not None:
            if abs(entry.timestamp - previous_ts) < 1e-9:
                if "duplicate_timestamp" not in entry.reasons:
                    entry.reasons.append("duplicate_timestamp")
        if entry.timestamp is not None:
            previous_ts = entry.timestamp
        if entry.mask_path is not None:
            try:
                mask = read_png(entry.mask_path)
            except Exception:
                mask = None
                if "invalid_mask" not in entry.reasons:
                    entry.reasons.append("invalid_mask")
            if mask is not None and not np.any(mask > 0):
                if "empty_mask" not in entry.reasons:
                    entry.reasons.append("empty_mask")
        entry.editable = not entry.reasons

    return AlignmentResult(
        data_root=root,
        dataset_name=str(metadata.get("name", root.name)),
        seed=int(metadata.get("seed", 20261208)),
        entries=entries,
        dataset_sha256=_input_hash(root, frames_dir, masks_dir),
        metadata=metadata,
        frames_dir=frames_dir,
        masks_dir=masks_dir,
    )


def write_alignment_result(
    result: AlignmentResult, out_dir: str | Path
) -> Path:
    out = Path(out_dir)
    ensure_dir(out)
    payload = {
        "format": "tomato-timelapse-alignment-v1",
        "dataset_name": result.dataset_name,
        "seed": result.seed,
        "dataset_sha256": result.dataset_sha256,
        "frames_directory": result.frames_dir,
        "masks_directory": result.masks_dir,
        "frames": [e.as_dict(result.data_root) for e in result.entries],
        "summary": result.summary(),
        "truth_isolation": "ground_truth files are not included in dataset_sha256",
    }
    path = out / "alignment.json"
    write_json(path, payload)
    return path


def write_alignment_crops(
    result: AlignmentResult, out_dir: str | Path
) -> dict[str, Any]:
    """Write fruit crops, crop masks and object-free background views."""

    out = Path(out_dir)
    fruit_dir = ensure_dir(out / "fruit")
    fruit_mask_dir = ensure_dir(out / "fruit_mask")
    background_dir = ensure_dir(out / "background")
    written: list[str] = []
    skipped: list[dict[str, Any]] = []
    for entry in result.entries:
        if entry.frame_path is None or entry.mask_path is None:
            skipped.append(
                {
                    "frame_id": entry.frame_id,
                    "reason": "missing frame or mask",
                }
            )
            continue
        frame = read_png(entry.frame_path)
        mask_raw = read_png(entry.mask_path)
        mask = mask_raw > 0
        if frame.ndim != 3 or frame.shape[2] != 3:
            raise ValueError(f"{entry.frame_id}: frame must be RGB")
        if mask.shape != frame.shape[:2]:
            raise ValueError(f"{entry.frame_id}: mask/frame shape mismatch")
        bb = bbox(mask)
        if bb is None:
            skipped.append({"frame_id": entry.frame_id, "reason": "empty mask"})
            continue
        x0, y0, x1, y1 = bb
        crop = frame[y0:y1, x0:x1]
        crop_mask = (mask[y0:y1, x0:x1].astype(np.uint8) * 255)
        background = frame.copy()
        background[mask] = 0
        write_png(fruit_dir / f"{entry.frame_id}.png", crop)
        write_png(fruit_mask_dir / f"{entry.frame_id}.png", crop_mask)
        write_png(background_dir / f"{entry.frame_id}.png", background)
        written.extend(
            [
                f"fruit/{entry.frame_id}.png",
                f"fruit_mask/{entry.frame_id}.png",
                f"background/{entry.frame_id}.png",
            ]
        )
    manifest = {
        "format": "tomato-timelapse-alignment-crops-v1",
        "files": {name: sha256_file(out / name) for name in sorted(written)},
        "written": sorted(written),
        "skipped": skipped,
    }
    write_json(out / "crops_manifest.json", manifest)
    return manifest
