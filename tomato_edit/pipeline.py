"""Full offline edit run: align, generate, composite, detect and ledger."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import numpy as np

from . import config
from .align import load_alignment, write_alignment_crops, write_alignment_result
from .drift import analyze_pair, classify_growth
from .editing import EditedFrame, produce_edit
from .editing import step_log_payload
from .io import (
    ensure_dir,
    list_relative_files,
    read_png,
    sha256_bytes,
    sha256_file,
    write_json,
    write_png,
)
from .masks import boundary_coords, bbox


def _rounded(value: float, ndigits: int = 8) -> float:
    out = round(float(value), ndigits)
    return 0.0 if out == -0.0 else out


def _round_nested(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _round_nested(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_round_nested(v) for v in value]
    if isinstance(value, tuple):
        return [_round_nested(v) for v in value]
    if isinstance(value, (np.floating, float)):
        return _rounded(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    return value


def _first_drift(mask: np.ndarray) -> dict[str, Any]:
    return {
        "flagged": False,
        "reasons": [],
        "basis": {
            "previous_frame_id": None,
            "first_editable_frame": True,
            "boundary_displacement_px": 0.0,
            "boundary_displacement_mean_px": 0.0,
            "boundary_displacement_max_px": 0.0,
            "flow_inconsistency_px": 0.0,
            "flow_inconsistency_max_px": 0.0,
            "flicker_pixels": 0,
            "flicker_ratio": 0.0,
            "flow_tv": 0.0,
            "flow_smoothness": 1.0,
            "area_growth_ratio": 0.0,
            "thresholds": {},
        },
        "boundary_coords": boundary_coords(mask),
        "flicker_coords": [],
    }


def _skipped_drift() -> dict[str, Any]:
    return {
        "flagged": False,
        "reasons": ["skipped_ineditable"],
        "basis": {
            "status": "skipped_ineditable",
            "thresholds": {},
        },
        "boundary_coords": [],
        "flicker_coords": [],
    }


def _growth_info(
    masks: list[np.ndarray], mode: str
) -> tuple[str, dict[str, Any], config.DriftThresholds]:
    classification = classify_growth(masks)
    if mode not in ("auto", "slow", "fast"):
        raise ValueError("growth mode must be auto, slow or fast")
    if mode == "auto":
        growth = classification["growth_class"]
        source = "mask_area_auto"
    else:
        growth = mode
        source = "explicit"
    thresholds = config.thresholds_for(growth)
    classification["threshold_used"] = thresholds.as_dict()
    info = {
        "mode": mode,
        "class": growth,
        "source": source,
        "classification": classification,
        "thresholds": thresholds.as_dict(),
    }
    return growth, info, thresholds


def _write_step_log(
    out: Path,
    frame_id: str,
    edited: EditedFrame,
    mask_sha256: str,
) -> str:
    rel = f"logs/{frame_id}.json"
    write_json(out / rel, step_log_payload(edited, mask_sha256))
    return rel


def _edited_record(
    out: Path,
    entry: Any,
    edited: EditedFrame,
    original_frame: np.ndarray,
    mask: np.ndarray,
    drift: dict[str, Any],
    band: int,
) -> dict[str, Any]:
    frame_id = entry.frame_id
    mask_sha = sha256_bytes(mask.astype(np.uint8).tobytes())
    edited_rel = f"edited/{frame_id}.png"
    bb = bbox(mask)
    assert bb is not None
    x0, y0, x1, y1 = bb
    object_crop = edited.appearance.object_full[y0:y1, x0:x1]
    mask_crop = mask[y0:y1, x0:x1].astype(np.uint8) * 255
    object_rel = f"object/{frame_id}.png"
    object_mask_rel = f"object_mask/{frame_id}.png"
    write_png(out / edited_rel, edited.composite.image)
    write_png(out / object_rel, object_crop)
    write_png(out / object_mask_rel, mask_crop)
    step_log_rel = _write_step_log(out, frame_id, edited, mask_sha)

    outside_exact = bool(
        np.array_equal(
            edited.composite.image[~mask],
            original_frame[~mask],
        )
    )
    if not outside_exact:
        raise AssertionError(f"{frame_id}: composite changed pixels outside mask")

    comp = edited.composite.stats
    fidelity = float(comp["outside_change_rate"])
    drift_basis = drift.get("basis", {})
    record = {
        "frame_number": entry.frame_number,
        "frame_id": frame_id,
        "source_index": entry.source_index,
        "timestamp": round(float(entry.timestamp), 6),
        "editable": True,
        "status": "edited",
        "reasons": [],
        "sync": {"marker": entry.sync_marker, "ok": bool(entry.sync_ok)},
        "instruction": edited.condition.instruction.as_dict(),
        "mask": {
            "pixels": int(np.count_nonzero(mask)),
            "area_ratio": _rounded(edited.condition.area_ratio, 10),
            "bbox_xyxy": [int(x0), int(y0), int(x1), int(y1)],
            "checksum": mask_sha,
        },
        "latent": edited.condition.as_dict(),
        "generation": {
            "steps": edited.generation.steps,
            "initial_checksum": edited.generation.initial_checksum,
            "final_checksum": edited.generation.final_checksum,
            "final_residual": edited.generation.final_residual,
            "log_ref": step_log_rel,
            "log_step_count": len(edited.generation.log),
        },
        "appearance": _round_nested(edited.appearance.stats),
        "composite": _round_nested(comp),
        "fidelity": _rounded(fidelity),
        "outside_exact": outside_exact,
        "temporal": {
            "previous_frame_id": drift_basis.get("previous_frame_id"),
            "flow_smoothness": drift_basis.get("flow_smoothness", 1.0),
            "flow_tv": drift_basis.get("flow_tv", 0.0),
            "area_growth_ratio": drift_basis.get("area_growth_ratio", 0.0),
        },
        "drift": {
            "flagged": bool(drift["flagged"]),
            "reasons": list(drift["reasons"]),
            "basis": _round_nested(drift_basis),
            "boundary_coords": drift["boundary_coords"],
            "flicker_coords": drift["flicker_coords"],
        },
        "refs": {
            "edited": edited_rel,
            "object": object_rel,
            "object_mask": object_mask_rel,
            "step_log": step_log_rel,
            "ledger": f"ledger/{frame_id}.json",
        },
        "hashes": {
            "edited_sha256": sha256_file(out / edited_rel),
            "object_sha256": sha256_file(out / object_rel),
            "object_mask_sha256": sha256_file(out / object_mask_rel),
            "step_log_sha256": sha256_file(out / step_log_rel),
        },
        "band": int(band),
    }
    return _round_nested(record)


def _skipped_record(entry: Any, thresholds: config.DriftThresholds) -> dict[str, Any]:
    drift = _skipped_drift()
    drift["basis"]["thresholds"] = thresholds.as_dict()
    return _round_nested(
        {
            "frame_number": entry.frame_number,
            "frame_id": entry.frame_id,
            "source_index": entry.source_index,
            "timestamp": None
            if entry.timestamp is None
            else round(float(entry.timestamp), 6),
            "editable": False,
            "status": "skipped",
            "reasons": list(entry.reasons),
            "sync": {"marker": entry.sync_marker, "ok": bool(entry.sync_ok)},
            "instruction": entry.instruction_text,
            "mask": None,
            "latent": None,
            "generation": None,
            "appearance": None,
            "composite": None,
            "fidelity": None,
            "outside_exact": None,
            "temporal": {
                "previous_frame_id": None,
                "flow_smoothness": None,
                "flow_tv": None,
                "area_growth_ratio": None,
            },
            "drift": drift,
            "refs": None,
            "hashes": None,
            "band": None,
        }
    )


def run_edit(
    data_dir: str | Path,
    out_dir: str | Path,
    *,
    seed: int | None = None,
    growth_mode: str = "auto",
    band: int = config.BOUNDARY_BAND,
    overwrite: bool = False,
) -> Path:
    """Run the complete edit/detect/ledger pipeline."""

    out = Path(out_dir)
    if out.exists():
        if not overwrite:
            raise FileExistsError(f"{out} exists; use --overwrite")
        shutil.rmtree(out)
    ensure_dir(out)
    for sub in ("edited", "object", "object_mask", "logs", "ledger", "aligned"):
        ensure_dir(out / sub)

    alignment = load_alignment(data_dir)
    run_seed = int(alignment.seed if seed is None else seed)
    write_alignment_result(alignment, out)
    write_alignment_crops(alignment, out / "aligned")

    editable_masks: list[np.ndarray] = []
    for entry in alignment.editable_entries:
        assert entry.mask_path is not None
        editable_masks.append(read_png(entry.mask_path) > 0)
    growth, growth_info, thresholds = _growth_info(editable_masks, growth_mode)

    records: list[dict[str, Any]] = []
    previous: tuple[np.ndarray, np.ndarray, str] | None = None
    for entry in alignment.entries:
        if not entry.editable:
            records.append(_skipped_record(entry, thresholds))
            continue
        assert entry.frame_path is not None and entry.mask_path is not None
        assert entry.instruction_text is not None
        original = read_png(entry.frame_path)
        mask = read_png(entry.mask_path) > 0
        if original.ndim != 3 or original.shape[2] != 3:
            raise ValueError(f"{entry.frame_id}: expected RGB frame")
        if mask.shape != original.shape[:2]:
            raise ValueError(f"{entry.frame_id}: mask/frame shape mismatch")
        edited = produce_edit(
            original,
            mask,
            entry.instruction_text,
            frame_id=entry.frame_id,
            frame_number=entry.frame_number,
            seed=run_seed,
            band=band,
        )
        if previous is None:
            drift = _first_drift(mask)
            drift["basis"]["thresholds"] = thresholds.as_dict()
        else:
            drift = analyze_pair(
                previous[0],
                edited.composite.image,
                previous[1],
                mask,
                thresholds,
            )
            drift["basis"]["previous_frame_id"] = previous[2]
        record = _edited_record(
            out, entry, edited, original, mask, drift, band
        )
        records.append(record)
        previous = (edited.composite.image, mask, entry.frame_id)

    for record in records:
        write_json(
            out / "ledger" / f"{record['frame_id']}.json",
            record,
        )

    index = {
        "format": "tomato-timelapse-ledger-index-v1",
        "frames": [
            {
                "frame_number": r["frame_number"],
                "frame_id": r["frame_id"],
                "status": r["status"],
                "drift": bool(r["drift"]["flagged"]),
                "ledger_ref": f"ledger/{r['frame_id']}.json",
            }
            for r in records
        ],
    }
    write_json(out / "ledger" / "index.json", index)

    drift_frames = [
        {
            "frame_number": r["frame_number"],
            "frame_id": r["frame_id"],
            "timestamp": r["timestamp"],
            "reasons": r["drift"]["reasons"],
            "basis": r["drift"]["basis"],
            "boundary_coords": r["drift"]["boundary_coords"],
            "flicker_coords": r["drift"]["flicker_coords"],
            "fidelity": r["fidelity"],
            "ledger_ref": f"ledger/{r['frame_id']}.json",
        }
        for r in records
        if r["editable"] and r["drift"]["flagged"]
    ]
    edited_records = [r for r in records if r["editable"]]
    outside_changed_total = sum(
        int(r["composite"]["outside_changed_pixels"]) for r in edited_records
    )
    ledger = {
        "format": "tomato-timelapse-consistency-ledger-v1",
        "version": config.VERSION,
        "dataset": {
            "name": alignment.dataset_name,
            "sha256": alignment.dataset_sha256,
            "frames_total": len(records),
        },
        "run": {
            "seed": run_seed,
            "growth": growth_info,
            "band": int(band),
            "editable_frames": len(edited_records),
            "skipped_frames": len(records) - len(edited_records),
            "drift_frames": len(drift_frames),
            "outside_changed_pixels_total": outside_changed_total,
        },
        "summary": {
            "mean_fidelity": _rounded(
                float(np.mean([r["fidelity"] for r in edited_records]))
                if edited_records
                else 0.0
            ),
            "max_fidelity": _rounded(
                max((r["fidelity"] for r in edited_records), default=0.0)
            ),
            "mean_flow_smoothness": _rounded(
                float(
                    np.mean(
                        [
                            r["temporal"]["flow_smoothness"]
                            for r in edited_records
                            if r["temporal"]["flow_smoothness"] is not None
                        ]
                    )
                )
                if edited_records
                else 0.0
            ),
            "drift_frame_ids": [d["frame_id"] for d in drift_frames],
        },
        "drift_frames": drift_frames,
        "frames": records,
        "truth_isolation": (
            "ground_truth is absent from dataset.sha256 and was not read by "
            "alignment, generation or drift detection"
        ),
    }
    write_json(out / "ledger.json", ledger)
    run_config = {
        "format": "tomato-timelapse-run-config-v1",
        "dataset_name": alignment.dataset_name,
        "dataset_sha256": alignment.dataset_sha256,
        "data_dir": str(Path(data_dir).resolve()),
        "seed": run_seed,
        "growth_mode": growth_mode,
        "growth_class": growth,
        "band": int(band),
        "thresholds": thresholds.as_dict(),
    }
    write_json(out / "run_config.json", run_config)

    rel_files = list_relative_files(out, suffixes=(".png", ".json"))
    rel_files = [
        p
        for p in rel_files
        if p not in ("manifest.json", "run_config.json")
    ]
    manifest = {
        "format": "tomato-timelapse-run-manifest-v1",
        "dataset_sha256": alignment.dataset_sha256,
        "seed": run_seed,
        "files": {rel: sha256_file(out / rel) for rel in rel_files},
        "file_count": len(rel_files),
    }
    write_json(out / "manifest.json", manifest)
    return out
