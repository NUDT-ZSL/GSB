"""处理台主编排：生成 -> 平场 -> 配准 -> 残差合成 -> 片段 -> 存储 -> 诊断 -> 核验。"""

from __future__ import annotations

import io
import os

import numpy as np

from .composite import composite_keyframe
from .config import PipelineConfig
from .diagnostics import render_event_sheet
from .flatfield import correct_event
from .generator import generate_dataset
from .registration import register_event
from .sequence import SequenceFrame, build_segments
from .storage import connect, source_hash, upsert_event_result
from .utils import (
    load_png, save_png, to_uint8, write_json,
    sha256_array, json_dumps,
)
from .verification import verify_event, verify_segments


def _png_bytes(frame_u8: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    from PIL import Image
    Image.fromarray(frame_u8, mode="L").save(
        buffer, format="PNG", optimize=False, compress_level=6
    )
    return buffer.getvalue()


def run_pipeline(work_dir: str,
                 config: PipelineConfig | None = None,
                 strict: bool = False) -> dict:
    config = config or PipelineConfig()
    dataset_dir = os.path.join(work_dir, "dataset")
    output_dir = os.path.join(work_dir, "output")
    db_path = os.path.join(work_dir, "irburst.db")
    for sub in ("corrected", "gain", "keyframes", "masks", "diagnostics"):
        os.makedirs(os.path.join(output_dir, sub), exist_ok=True)

    manifest = generate_dataset(dataset_dir, config.generator)
    truth_by_id = {f["frame_id"]: f for f in manifest["frames"]}
    events: dict[str, list[dict]] = {}
    for record in manifest["frames"]:
        events.setdefault(record["event_id"], []).append(record)

    conn = connect(db_path)
    all_errors: list[dict] = []
    event_reports: list[dict] = []
    storage_records: list[dict] = []
    pending_storage: list[dict] = []
    sequence_frames: list[SequenceFrame] = []

    gain_cap = config.flat.gain_cap_ratio * float(manifest["gain_peak"])

    for event_id in sorted(events):
        records = sorted(events[event_id], key=lambda r: r["index_in_event"])
        frame_ids = [r["frame_id"] for r in records]
        raw_frames = [
            load_png(os.path.join(dataset_dir, r["frame_png"]))
            for r in records
        ]
        raw_float = [f.astype(np.float64) / 255.0 for f in raw_frames]
        plate_u8 = load_png(os.path.join(
            dataset_dir, manifest["background_plates"][event_id]))
        plate_float = plate_u8.astype(np.float64) / 255.0

        flat = correct_event(
            raw_float, frame_ids, config.flat,
            truth_gain_peak=float(manifest["gain_peak"]), strict=strict,
        )
        plate_corrected = np.clip(
            plate_float / flat.gain_field, 0.0, 1.0)
        for frame_id, corrected in zip(frame_ids, flat.corrected_frames):
            save_png(os.path.join(output_dir, "corrected", f"{frame_id}.png"),
                     to_uint8(corrected))
        save_png(os.path.join(output_dir, "gain", f"{event_id}_gain.png"),
                 to_uint8(flat.gain_field / flat.gain_field.max()))
        write_json(os.path.join(output_dir, "gain", f"{event_id}_gain.json"), {
            "event_id": event_id,
            "coefficients": list(flat.coefficients),
            "residual": round(flat.residual, 6),
            "gain_peak_estimate": round(flat.gain_peak_estimate, 6),
            "gain_cap": round(gain_cap, 6),
        })
        if flat.residual > config.flat.residual_threshold:
            from .errors import FlatFieldError
            all_errors.append(FlatFieldError(
                ",".join(frame_ids), flat.residual,
                config.flat.residual_threshold,
            ).to_dict())

        registered, estimates, reg_errors = register_event(
            plate_corrected, flat.corrected_frames, frame_ids,
            config.registration, strict
        )
        all_errors.extend(e.to_dict() for e in reg_errors)

        composite = composite_keyframe(
            registered, frame_ids, flat.gain_field, config.composite
        )
        keyframe_u8 = to_uint8(composite["keyframe"])
        mask_u8 = composite["mask"].astype(np.uint8) * 255
        keyframe_path = os.path.join(output_dir, "keyframes", f"{event_id}.png")
        mask_path = os.path.join(output_dir, "masks", f"{event_id}_mask.png")
        save_png(keyframe_path, keyframe_u8)
        save_png(mask_path, mask_u8)

        truth_frames = [
            {**truth_by_id[fid],
             "mask_path": os.path.join(dataset_dir, truth_by_id[fid]["mask_png"])}
            for fid in frame_ids
        ]
        report = verify_event(
            event_id=event_id, truth_frames=truth_frames,
            estimates=estimates, detected_mask=composite["mask"],
            flat_residual=flat.residual,
            gain_peak_estimate=flat.gain_peak_estimate, gain_cap=gain_cap,
            keyframe=composite["keyframe"],
            subpixel_tolerance=config.registration.subpixel_tolerance,
            iou_threshold=config.composite.iou_threshold,
        )
        report["best_frame_id"] = composite["best_frame_id"]
        event_reports.append(report)

        sharpness_map = {m.frame_id: m.sharpness for m in composite["metrics"]}
        snr_map = {m.frame_id: m.snr for m in composite["metrics"]}
        for record in records:
            sequence_frames.append(SequenceFrame(
                frame_id=record["frame_id"], event_id=event_id,
                camera_id=record["camera_id"], tick=record["tick"],
                content_hash=record["frame_sha256"],
                sharpness=sharpness_map[record["frame_id"]],
                snr=snr_map[record["frame_id"]],
            ))

        # 重拍/重布点：清晰度或信噪比处于事件内较低水平的帧
        sharp_values = [m.sharpness for m in composite["metrics"]]
        snr_values = [m.snr for m in composite["metrics"]]
        sharp_cut = np.median(sharp_values) * 0.8
        snr_cut = np.median(snr_values) * 0.8
        reshoot = [
            m.frame_id for m in composite["metrics"]
            if m.sharpness < sharp_cut or m.snr < snr_cut
        ]
        sheet = render_event_sheet(
            event_id, registered[0], registered, frame_ids,
            composite["background"], composite["mask"],
            composite["keyframe"], reshoot,
        )
        with open(os.path.join(output_dir, "diagnostics",
                               f"{event_id}_sheet.png"), "wb") as fh:
            fh.write(sheet)

        frame_hashes = [r["frame_sha256"] for r in records]
        src_hash = source_hash(event_id, frame_hashes,
                               config.pipeline_version)
        pending_storage.append({
            "event_id": event_id,
            "camera_id": records[0]["camera_id"],
            "frame_records": [
                {"frame_id": r["frame_id"], "tick": r["tick"],
                 "frame_sha256": r["frame_sha256"]} for r in records],
            "source_hash": src_hash,
            "keyframe_png": _png_bytes(keyframe_u8),
            "mask_png": _png_bytes(mask_u8),
            "keyframe_hash": sha256_array(keyframe_u8),
            "mask_hash": sha256_array(mask_u8),
            "best_frame_id": composite["best_frame_id"],
            "iou": report["mask"]["iou"],
            "flat_residual": flat.residual,
        })

    segments, repairs, seq_errors = build_segments(
        sequence_frames, config.sequence, strict
    )
    all_errors.extend(e.to_dict() for e in seq_errors)
    event_to_segments: dict[str, list] = {}
    for segment in segments:
        event_ids = {frame["event_id"] for frame in segment["frames"]}
        for event_id in event_ids:
            event_to_segments.setdefault(event_id, []).append(segment)

    for item in pending_storage:
        event_id = item["event_id"]
        storage_out = upsert_event_result(
            conn=conn, event_id=event_id,
            camera_id=item["camera_id"],
            frame_records=item["frame_records"],
            pipeline_version=config.pipeline_version,
            source=item["source_hash"],
            keyframe_png=item["keyframe_png"],
            mask_png=item["mask_png"],
            keyframe_hash=item["keyframe_hash"],
            mask_hash=item["mask_hash"],
            best_frame_id=item["best_frame_id"],
            iou_value=item["iou"],
            flat_residual=item["flat_residual"],
            segment_payloads=event_to_segments.get(event_id, []),
        )
        storage_records.append(storage_out)

    segment_check = verify_segments(segments, manifest)
    report_path = os.path.join(output_dir, "verification_report.json")
    full_report = {
        "schema": "irburst.report.v1",
        "pipeline_version": config.pipeline_version,
        "config": config.to_dict(),
        "events": event_reports,
        "segments": segment_check,
        "segment_index": segments,
        "repairs": repairs,
        "errors": all_errors,
        "storage": storage_records,
        "acceptance": {
            "registration_pass": all(e["registration"]["pass"]
                                     for e in event_reports),
            "mask_pass": all(e["mask"]["pass"] for e in event_reports),
            "flat_pass": all(e["flat_field"]["residual"]
                             <= config.flat.residual_threshold
                             for e in event_reports),
            "sequence_pass": segment_check["pass"],
        },
    }
    write_json(report_path, full_report)
    conn.close()
    return full_report
