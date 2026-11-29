"""Version-aware palette/blend revisions and incremental re-encoding."""

from __future__ import annotations

import copy
import csv
from pathlib import Path
from typing import Any

import numpy as np

from .codec import encode_layer_stream, stream_path
from .reconstruct import decode_stream_set
from .util import ensure_dir, read_json, sha256_bytes, write_json


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _base_state(
    layout: dict[str, Any],
) -> dict[tuple[int, int], dict[str, Any]]:
    state: dict[tuple[int, int], dict[str, Any]] = {}
    for layer in layout["layers"]:
        layer_id = int(layer["layer_id"])
        for frame in layout["frames"]:
            frame_index = int(frame["frame_index"])
            shot_id = int(frame["shot_id"])
            weight = next(
                item
                for item in layout["blend_table"]["weights"]
                if int(item["layer_id"]) == layer_id
                and int(item["shot_id"]) == shot_id
            )
            state[(layer_id, frame_index)] = {
                "palette_version": int(layer["palette_version"]),
                "palette": copy.deepcopy(layer["palette"]),
                "blend_version": int(weight["blend_version"]),
                "blend_alpha": float(weight["alpha"]),
                "revision_id": 1,
            }
    return state


def _apply_revision_state(
    layout: dict[str, Any],
    revision: dict[str, Any],
) -> dict[tuple[int, int], dict[str, Any]]:
    state = _base_state(layout)
    for update in revision["palette_updates"]:
        layer_id = int(update["layer_id"])
        for frame_index in range(int(update["frame_start"]), int(update["frame_end"]) + 1):
            item = state[(layer_id, frame_index)]
            item["palette_version"] = int(update["palette_version"])
            item["palette"] = copy.deepcopy(update["palette"])
    for update in revision["blend_updates"]:
        layer_id = int(update["layer_id"])
        for frame_index in range(int(update["frame_start"]), int(update["frame_end"]) + 1):
            item = state[(layer_id, frame_index)]
            item["blend_version"] = int(update["blend_version"])
            item["blend_alpha"] = float(update["alpha"])
    base_state = _base_state(layout)
    for key, item in state.items():
        baseline = base_state[key]
        if (
            item["palette_version"] != baseline["palette_version"]
            or item["blend_version"] != baseline["blend_version"]
        ):
            item["revision_id"] = int(revision["revision_id"])
    return state


def _revised_targets(
    layout: dict[str, Any],
    labels: np.ndarray,
    base_targets: np.ndarray,
    state: dict[tuple[int, int], dict[str, Any]],
) -> np.ndarray:
    targets = base_targets.copy()
    for layer_index, layer in enumerate(layout["layers"]):
        layer_id = int(layer["layer_id"])
        for frame in layout["frames"]:
            frame_index = int(frame["frame_index"])
            item = state[(layer_id, frame_index)]
            if item["palette_version"] == int(layer["palette_version"]):
                continue
            colors = np.asarray([entry["rgb"] for entry in item["palette"]], dtype=np.uint8)
            layer_labels = labels[frame_index, layer_index]
            valid = layer_labels < len(colors)
            frame_target = targets[frame_index, layer_index]
            frame_target[valid] = colors[layer_labels[valid]]
    return targets


def _revised_frames(
    layout: dict[str, Any],
    masks: np.ndarray,
    targets: np.ndarray,
    state: dict[tuple[int, int], dict[str, Any]],
) -> np.ndarray:
    n_frames, _, height, width = masks.shape
    background = np.asarray(layout["blend_table"]["background_rgb"], dtype=np.float64)
    frames = np.zeros((n_frames, height, width, 3), dtype=np.uint8)
    for frame in layout["frames"]:
        frame_index = int(frame["frame_index"])
        image = np.broadcast_to(background, (height, width, 3)).copy()
        for layer_index, layer in enumerate(layout["layers"]):
            layer_id = int(layer["layer_id"])
            alpha = float(state[(layer_id, frame_index)]["blend_alpha"])
            mask = masks[frame_index, layer_index]
            alpha_rgb = (mask.astype(np.float64) * alpha)[..., None]
            image = (
                image * (1.0 - alpha_rgb)
                + targets[frame_index, layer_index].astype(np.float64) * alpha_rgb
            )
        frames[frame_index] = np.clip(np.rint(image), 0, 255).astype(np.uint8)
    return frames


def _segments_from_changes(
    layout: dict[str, Any],
    base_state: dict[tuple[int, int], dict[str, Any]],
    revision_state: dict[tuple[int, int], dict[str, Any]],
) -> list[dict[str, Any]]:
    timestamp = {
        int(frame["frame_index"]): int(frame["timestamp_ms"]) for frame in layout["frames"]
    }
    segments: list[dict[str, Any]] = []
    for layer in layout["layers"]:
        layer_id = int(layer["layer_id"])
        changed_frames = [
            frame_index
            for frame_index in range(len(layout["frames"]))
            if (
                revision_state[(layer_id, frame_index)]["palette_version"]
                != base_state[(layer_id, frame_index)]["palette_version"]
                or revision_state[(layer_id, frame_index)]["blend_version"]
                != base_state[(layer_id, frame_index)]["blend_version"]
            )
        ]
        if not changed_frames:
            continue
        start = previous = changed_frames[0]
        groups: list[list[int]] = []
        for frame_index in changed_frames[1:]:
            if frame_index == previous + 1:
                previous = frame_index
                continue
            groups.append(list(range(start, previous + 1)))
            start = previous = frame_index
        groups.append(list(range(start, previous + 1)))
        for group in groups:
            first = group[0]
            last = group[-1]
            baseline = base_state[(layer_id, first)]
            revised = revision_state[(layer_id, first)]
            changes = []
            if revised["palette_version"] != baseline["palette_version"]:
                changes.append("palette")
            if revised["blend_version"] != baseline["blend_version"]:
                changes.append("blend_weight")
            segments.append(
                {
                    "layer_id": layer_id,
                    "layer_name": layer["name"],
                    "frame_start": first,
                    "frame_end": last,
                    "timestamp_start_ms": timestamp[first],
                    "timestamp_end_ms": timestamp[last],
                    "frame_count": len(group),
                    "changes": changes,
                    "palette_version_from": baseline["palette_version"],
                    "palette_version_to": revised["palette_version"],
                    "blend_version_from": baseline["blend_version"],
                    "blend_version_to": revised["blend_version"],
                    "stream_paths": [
                        f"layer_{layer_id:02d}/{timestamp[frame_index]:06d}.wpl"
                        for frame_index in group
                    ],
                }
            )
    return segments


def _encode_stream(
    layout: dict[str, Any],
    targets: np.ndarray,
    masks: np.ndarray,
    state: dict[tuple[int, int], dict[str, Any]],
    qsteps: dict[int, dict[int, int]],
    layer_index: int,
    frame_index: int,
) -> bytes:
    layer = layout["layers"][layer_index]
    layer_id = int(layer["layer_id"])
    frame = layout["frames"][frame_index]
    shot_id = int(frame["shot_id"])
    item = state[(layer_id, frame_index)]
    return encode_layer_stream(
        layer_id=layer_id,
        layer_name=layer["name"],
        frame_index=frame_index,
        timestamp_ms=int(frame["timestamp_ms"]),
        shot_id=shot_id,
        image=targets[frame_index, layer_index],
        mask=masks[frame_index, layer_index],
        palette=item["palette"],
        palette_version=int(item["palette_version"]),
        blend_version=int(item["blend_version"]),
        blend_alpha=float(item["blend_alpha"]),
        background_rgb=layout["blend_table"]["background_rgb"],
        layer_order=layout["layer_order"],
        qstep=int(qsteps[layer_id][shot_id]),
        revision_id=int(item["revision_id"]),
        block_size=int(layout["block_size"]),
    )


def _first_pixel_mismatch(
    layout: dict[str, Any],
    masks: np.ndarray,
    partial_frames: np.ndarray,
    full_frames: np.ndarray,
    partial_layers: np.ndarray,
    full_layers: np.ndarray,
) -> dict[str, Any] | None:
    difference = np.any(partial_frames != full_frames, axis=3)
    if not difference.any():
        return None
    frame_index, y, x = np.argwhere(difference)[0]
    frame_index = int(frame_index)
    y = int(y)
    x = int(x)
    candidate_layers = [
        int(layer["layer_id"])
        for layer_index, layer in enumerate(layout["layers"])
        if masks[frame_index, layer_index, y, x]
    ]
    differing_layers = [
        int(layer["layer_id"])
        for layer_index, layer in enumerate(layout["layers"])
        if not np.array_equal(
            partial_layers[frame_index, layer_index, y, x],
            full_layers[frame_index, layer_index, y, x],
        )
    ]
    layer_id = (
        differing_layers[-1]
        if differing_layers
        else (candidate_layers[-1] if candidate_layers else None)
    )
    return {
        "frame_index": frame_index,
        "timestamp_ms": int(layout["frames"][frame_index]["timestamp_ms"]),
        "layer_id": layer_id,
        "pixel": {"x": x, "y": y},
        "partial_rgb": partial_frames[frame_index, y, x].astype(int).tolist(),
        "full_rgb": full_frames[frame_index, y, x].astype(int).tolist(),
    }


def revise_and_compare(
    project_dir: str | Path,
    base_output_dir: str | Path,
    output_dir: str | Path,
) -> dict[str, Any]:
    project_path = Path(project_dir)
    base_path = Path(base_output_dir)
    out = ensure_dir(output_dir)
    source_dir = ensure_dir(out / "source")
    layout = read_json(project_path / "layout.json")
    revision = read_json(project_path / "revision.json")
    labels = np.load(project_path / "ground_truth" / "labels.npy", allow_pickle=False)
    masks = np.load(project_path / "ground_truth" / "masks.npy", allow_pickle=False)
    base_targets = np.load(project_path / "layer_targets.npy", allow_pickle=False)
    base_state = _base_state(layout)
    revision_state = _apply_revision_state(layout, revision)
    targets = _revised_targets(layout, labels, base_targets, revision_state)
    frames = _revised_frames(layout, masks, targets, revision_state)
    np.save(source_dir / "layer_targets.npy", targets, allow_pickle=False)
    np.save(source_dir / "frames.npy", frames, allow_pickle=False)
    write_json(source_dir / "layout.json", layout)
    write_json(source_dir / "revision.json", revision)

    timeline_rows: list[dict[str, Any]] = []
    for layer in layout["layers"]:
        layer_id = int(layer["layer_id"])
        for frame in layout["frames"]:
            frame_index = int(frame["frame_index"])
            item = revision_state[(layer_id, frame_index)]
            timeline_rows.append(
                {
                    "layer_id": layer_id,
                    "frame_index": frame_index,
                    "timestamp_ms": int(frame["timestamp_ms"]),
                    "shot_id": int(frame["shot_id"]),
                    "palette_version": int(item["palette_version"]),
                    "blend_version": int(item["blend_version"]),
                    "revision_id": int(item["revision_id"]),
                    "blend_alpha": float(item["blend_alpha"]),
                }
            )
    _write_csv(
        source_dir / "version_timeline.csv",
        [
            "layer_id",
            "frame_index",
            "timestamp_ms",
            "shot_id",
            "palette_version",
            "blend_version",
            "revision_id",
            "blend_alpha",
        ],
        timeline_rows,
    )

    segments = _segments_from_changes(layout, base_state, revision_state)
    affected = {
        (int(segment["layer_id"]), int(frame_index))
        for segment in segments
        for frame_index in range(
            int(segment["frame_start"]), int(segment["frame_end"]) + 1
        )
    }
    write_json(
        source_dir / "affected_segments.json",
        {
            "revision_id": int(revision["revision_id"]),
            "selection_basis": "PPS palette_version/blend_version timeline changes",
            "segments": segments,
            "affected_stream_count": len(affected),
        },
    )

    budget_plan = read_json(base_path / "rate" / "budget_plan.json")
    qsteps: dict[int, dict[int, int]] = {}
    for layer in layout["layers"]:
        layer_id = int(layer["layer_id"])
        qsteps[layer_id] = {
            int(shot["shot_id"]): int(
                budget_plan["selected"][str(layer_id)][str(shot["shot_id"])]["qstep"]
            )
            for shot in layout["shots"]
        }

    partial_dir = ensure_dir(out / "streams_partial")
    full_dir = ensure_dir(out / "streams_full")
    reuse_rows: list[dict[str, Any]] = []
    for layer_index, layer in enumerate(layout["layers"]):
        layer_id = int(layer["layer_id"])
        for frame in layout["frames"]:
            frame_index = int(frame["frame_index"])
            timestamp = int(frame["timestamp_ms"])
            relative = Path(f"layer_{layer_id:02d}") / f"{timestamp:06d}.wpl"
            base_path_stream = stream_path(base_path / "streams", layer_id, timestamp)
            partial_path = partial_dir / relative
            full_path = full_dir / relative
            base_bytes = base_path_stream.read_bytes()
            if (layer_id, frame_index) in affected:
                partial_bytes = _encode_stream(
                    layout, targets, masks, revision_state, qsteps, layer_index, frame_index
                )
                action = "reencoded"
            else:
                partial_bytes = base_bytes
                action = "reused"
            full_bytes = _encode_stream(
                layout, targets, masks, revision_state, qsteps, layer_index, frame_index
            )
            partial_path.parent.mkdir(parents=True, exist_ok=True)
            full_path.parent.mkdir(parents=True, exist_ok=True)
            partial_path.write_bytes(partial_bytes)
            full_path.write_bytes(full_bytes)
            if action == "reused" and partial_bytes != base_bytes:
                raise AssertionError("reused stream bytes changed")
            reuse_rows.append(
                {
                    "layer_id": layer_id,
                    "frame_index": frame_index,
                    "timestamp_ms": timestamp,
                    "stream": relative.as_posix(),
                    "action": action,
                    "base_bytes": len(base_bytes),
                    "result_bytes": len(partial_bytes),
                    "base_sha256": sha256_bytes(base_bytes),
                    "result_sha256": sha256_bytes(partial_bytes),
                    "bytes_unchanged": int(partial_bytes == base_bytes),
                    "partial_equals_full": int(partial_bytes == full_bytes),
                }
            )
    reuse_rows.sort(key=lambda row: (row["timestamp_ms"], row["layer_id"]))
    _write_csv(
        out / "reuse_manifest.csv",
        [
            "layer_id",
            "frame_index",
            "timestamp_ms",
            "stream",
            "action",
            "base_bytes",
            "result_bytes",
            "base_sha256",
            "result_sha256",
            "bytes_unchanged",
            "partial_equals_full",
        ],
        reuse_rows,
    )
    reused = [row for row in reuse_rows if row["action"] == "reused"]
    reencoded = [row for row in reuse_rows if row["action"] == "reencoded"]
    if not all(row["bytes_unchanged"] for row in reused):
        raise AssertionError("incremental re-encode modified a reused stream")
    if not all(row["partial_equals_full"] for row in reuse_rows):
        raise AssertionError("partial and full re-encode produced different layer streams")
    write_json(
        out / "reuse_manifest.json",
        {
            "reused_stream_count": len(reused),
            "reencoded_stream_count": len(reencoded),
            "reused_bytes": sum(row["result_bytes"] for row in reused),
            "reencoded_bytes": sum(row["result_bytes"] for row in reencoded),
            "all_reused_streams_byte_identical": True,
            "all_partial_streams_equal_full_reencode": True,
            "entries": reuse_rows,
        },
    )

    partial_frames, partial_layers, _, _ = decode_stream_set(layout, partial_dir)
    full_frames, full_layers, _, _ = decode_stream_set(layout, full_dir)
    np.save(out / "decoded_frames_partial.npy", partial_frames, allow_pickle=False)
    np.save(out / "decoded_frames_full.npy", full_frames, allow_pickle=False)
    all_equal = bool(np.array_equal(partial_frames, full_frames))
    mismatch = _first_pixel_mismatch(
        layout,
        masks,
        partial_frames,
        full_frames,
        partial_layers,
        full_layers,
    )
    report = {
        "revision_id": int(revision["revision_id"]),
        "affected_layers": sorted({int(segment["layer_id"]) for segment in segments}),
        "affected_segments": segments,
        "affected_stream_count": len(affected),
        "reused_stream_count": len(reused),
        "reencoded_stream_count": len(reencoded),
        "reused_bytes": sum(row["result_bytes"] for row in reused),
        "reencoded_bytes": sum(row["result_bytes"] for row in reencoded),
        "all_reused_streams_byte_identical": True,
        "partial_vs_full": {
            "all_pixels_equal": all_equal,
            "frames_compared": int(partial_frames.shape[0]),
            "pixels_compared_per_frame": int(
                partial_frames.shape[1] * partial_frames.shape[2]
            ),
            "first_mismatch": mismatch,
            "conclusion": (
                "partial re-encode and full re-encode are pixel-identical "
                "across the complete decoded sequence"
                if all_equal
                else "partial and full re-encode differ"
            ),
        },
    }
    write_json(out / "revision_report.json", report)
    return {
        "report": report,
        "partial_frames": partial_frames,
        "full_frames": full_frames,
        "segments": segments,
    }
