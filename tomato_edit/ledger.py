"""Readback and partial regeneration APIs for consistency ledgers."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .editing import produce_edit, step_log_payload
from .io import (
    ensure_dir,
    read_json,
    read_png,
    sha256_bytes,
    sha256_file,
    write_json,
    write_png,
)
from .masks import bbox


def read_run_config(run_dir: str | Path) -> dict[str, Any]:
    return read_json(Path(run_dir) / "run_config.json")


def read_ledger(run_dir: str | Path) -> dict[str, Any]:
    return read_json(Path(run_dir) / "ledger.json")


def read_index(run_dir: str | Path) -> dict[str, Any]:
    return read_json(Path(run_dir) / "ledger" / "index.json")


def resolve_frame_ref(run_dir: str | Path, frame: int | str) -> str:
    index = read_index(run_dir)
    text = str(frame)
    for item in index["frames"]:
        if isinstance(frame, int) or text.isdigit():
            if int(text) == int(item["frame_number"]):
                return str(item["ledger_ref"])
        if text == str(item["frame_id"]):
            return str(item["ledger_ref"])
    raise KeyError(f"frame not found: {frame!r}")


def read_frame_record(run_dir: str | Path, frame: int | str) -> dict[str, Any]:
    root = Path(run_dir)
    rel = resolve_frame_ref(root, frame)
    return read_json(root / rel)


def read_step_log(run_dir: str | Path, frame: int | str) -> dict[str, Any]:
    record = read_frame_record(run_dir, frame)
    if not record.get("refs"):
        raise KeyError(f"frame has no generation log: {record['frame_id']}")
    return read_json(Path(run_dir) / record["refs"]["step_log"])


def read_drift_frames(run_dir: str | Path) -> list[dict[str, Any]]:
    return list(read_ledger(run_dir).get("drift_frames", []))


def inspect_frame(run_dir: str | Path, frame: int | str) -> dict[str, Any]:
    """Return a compact readback payload for CLI/API consumers."""

    root = Path(run_dir)
    record = read_frame_record(root, frame)
    payload: dict[str, Any] = {
        "frame_number": record["frame_number"],
        "frame_id": record["frame_id"],
        "status": record["status"],
        "editable": record["editable"],
        "reasons": record["reasons"],
        "timestamp": record["timestamp"],
        "fidelity": record["fidelity"],
        "outside_exact": record["outside_exact"],
        "drift": record["drift"],
        "refs": record["refs"],
    }
    if record.get("refs"):
        payload["step_log"] = read_json(root / record["refs"]["step_log"])
    return payload


def regenerate_range(
    run_dir: str | Path,
    start: int,
    end: int,
    *,
    data_dir: str | Path | None = None,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Regenerate only frames ``start..end`` (inclusive frame numbers).

    The function reads the stored alignment/ledger metadata and only opens the
    selected frames and masks.  It does not run drift detection over the whole
    video.
    """

    root = Path(run_dir)
    start, end = int(start), int(end)
    if start < 1 or end < start:
        raise ValueError("invalid frame range")
    run_config = read_run_config(root)
    alignment = read_json(root / "alignment.json")
    if data_dir is None:
        data_dir = run_config.get("data_dir")
    if data_dir is None:
        raise ValueError(
            "dataset path unavailable; pass data_dir/--data explicitly"
        )
    data_root = Path(data_dir)
    if not data_root.is_dir():
        raise FileNotFoundError(f"dataset directory not found: {data_root}")
    entries = [
        e
        for e in alignment["frames"]
        if start <= int(e["frame_number"]) <= end
    ]
    if not entries:
        raise ValueError(f"no frames in range {start}..{end}")

    range_dir = root / "regenerated" / f"range_{start:04d}_{end:04d}"
    if range_dir.exists():
        if not overwrite:
            raise FileExistsError(f"{range_dir} exists; use overwrite")
        shutil.rmtree(range_dir)
    for sub in ("edited", "object", "object_mask", "logs"):
        ensure_dir(range_dir / sub)

    seed = int(run_config["seed"])
    band = int(run_config["band"])
    records: list[dict[str, Any]] = []
    written: list[str] = []
    for entry in entries:
        frame_number = int(entry["frame_number"])
        frame_id = str(entry["frame_id"])
        if not entry["editable"]:
            records.append(
                {
                    "frame_number": frame_number,
                    "frame_id": frame_id,
                    "status": "skipped",
                    "editable": False,
                    "reasons": entry["reasons"],
                    "fidelity": None,
                    "drift": None,
                    "matches_original": None,
                }
            )
            continue
        frame_rel = entry["frame_file"]
        mask_rel = entry["mask_file"]
        if not frame_rel or not mask_rel:
            raise ValueError(f"{frame_id}: missing frame/mask reference")
        frame = read_png(data_root / frame_rel)
        mask = read_png(data_root / mask_rel) > 0
        edited = produce_edit(
            frame,
            mask,
            entry["instruction"],
            frame_id=frame_id,
            frame_number=frame_number,
            seed=seed,
            band=band,
        )
        edited_rel = f"edited/{frame_id}.png"
        object_rel = f"object/{frame_id}.png"
        object_mask_rel = f"object_mask/{frame_id}.png"
        log_rel = f"logs/{frame_id}.json"
        write_png(range_dir / edited_rel, edited.composite.image)
        bb = bbox(mask)
        assert bb is not None
        x0, y0, x1, y1 = bb
        write_png(range_dir / object_rel, edited.appearance.object_full[y0:y1, x0:x1])
        write_png(range_dir / object_mask_rel, mask[y0:y1, x0:x1].astype(np.uint8) * 255)
        write_json(
            range_dir / log_rel,
            step_log_payload(
                edited,
                sha256_bytes(mask.astype(np.uint8).tobytes()),
            ),
        )
        original_edited = root / "edited" / f"{frame_id}.png"
        matches = None
        original_sha = None
        log_matches = None
        original_log_sha = None
        if original_edited.is_file():
            original_sha = sha256_file(original_edited)
            matches = original_sha == sha256_file(range_dir / edited_rel)
        original_log = root / "logs" / f"{frame_id}.json"
        if original_log.is_file():
            original_log_sha = sha256_file(original_log)
            log_matches = original_log_sha == sha256_file(range_dir / log_rel)
        written.extend([edited_rel, object_rel, object_mask_rel, log_rel])
        records.append(
            {
                "frame_number": frame_number,
                "frame_id": frame_id,
                "status": "edited",
                "editable": True,
                "reasons": [],
                "fidelity": float(edited.composite.stats["outside_change_rate"]),
                "outside_exact": bool(
                    np.array_equal(
                        edited.composite.image[~mask],
                        frame[~mask],
                    )
                ),
                "generation": {
                    "steps": edited.generation.steps,
                    "final_residual": edited.generation.final_residual,
                    "log_ref": log_rel,
                },
                "refs": {
                    "edited": edited_rel,
                    "object": object_rel,
                    "object_mask": object_mask_rel,
                    "step_log": log_rel,
                },
                "matches_original": matches,
                "matches_original_step_log": log_matches,
                "original_sha256": original_sha,
                "original_step_log_sha256": original_log_sha,
                "regenerated_sha256": sha256_file(range_dir / edited_rel),
                "drift": None,
            }
        )

    payload = {
        "format": "tomato-timelapse-range-regeneration-v1",
        "range": {"start": start, "end": end},
        "dataset_sha256": run_config["dataset_sha256"],
        "seed": seed,
        "band": band,
        "frames": records,
        "all_match_original": all(
            r["matches_original"] and (r["matches_original_step_log"] is not False)
            for r in records
            if r["status"] == "edited"
        )
        if any(r["status"] == "edited" for r in records)
        else True,
        "files": {rel: sha256_file(range_dir / rel) for rel in sorted(written)},
        "note": (
            "only the requested frame range and its masks were read; drift "
            "detection was not rerun"
        ),
    }
    write_json(range_dir / "regen_ledger.json", payload)
    return payload
